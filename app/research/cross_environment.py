"""Positive-only cross-environment scheduler discovery and guarded bootstrap checks."""

from __future__ import annotations

import argparse
import fcntl
import importlib
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import ROOT
from app.notifications.cutover import bounded_read, native_python, process_start
from app.research.admission import RESEARCH_GATE_DIR, ResearchAdmission

SCRIPT = "scripts/run_phase562_termux_scheduler.py"
RUNNER = "scripts/run_phase562_daily.sh"
STATE = "runtime/phase562_daily_scheduler_state.json"
CONFIRM = "LEGACY_RESEARCH_OFFLINE_CONFIRMED"
PROBE = "cross-env-probe.lock"
RESEARCH_SCRIPTS = {
    RUNNER, "scripts/run_phase562_daily_pipeline.sh",
    "scripts/run_phase562_forward_oos_automation.py", "scripts/run_phase565_evidence_integrity.py",
    "scripts/run_phase563_oos_promotion_gate.py", "scripts/run_phase568_oos_milestone_history.py",
    "scripts/run_phase566_oos_line_alert.py",
}


def token_matches(value: bytes, relative: str) -> bool:
    token = os.fsencode(relative)
    return value == token or value.endswith(b"/" + token)


def process_fields(directory: Path) -> tuple[str, int]:
    raw = bounded_read(directory / "stat", 4096)
    start = process_start(raw).decode("ascii")
    fields = raw[raw.rfind(b")") + 1:].split()
    return start, int(fields[1])


def environment(executable: bytes, args: list[bytes]) -> str:
    if native_python(executable):
        return "NATIVE_TERMUX"
    if executable == b"/data/data/com.termux/files/usr/bin/proot" and any(
        os.path.basename(arg) in (b"python", b"python3") or
        os.path.basename(arg).startswith(b"python3.") for arg in args[:3]
    ):
        return "PROOT_OBSERVED"
    return "OTHER_OR_UNVERIFIED"


def canonical_match(cwd: Path, value: str, expected: Path) -> str:
    """Resolve observed paths only; guest-only mappings are not guessed."""
    try:
        path = (cwd / value).resolve(strict=True)
        a, b = path.stat(), expected.resolve(strict=True).stat()
        if not stat.S_ISREG(a.st_mode) or not stat.S_ISREG(b.st_mode):
            return "UNVERIFIED"
        return "SAME_INODE" if (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino) else "DIFFERENT"
    except (OSError, ValueError, RuntimeError):
        return "UNVERIFIED"


def option(args: list[bytes], name: bytes, default: str) -> str:
    indexes = [i for i, value in enumerate(args) if value == name]
    if any(value.startswith(name + b"=") for value in args):
        raise ValueError("unsupported option form")
    if not indexes:
        return default
    if len(indexes) != 1 or indexes[0] + 1 >= len(args):
        raise ValueError("invalid option")
    value = os.fsdecode(args[indexes[0] + 1])
    if not value or value.startswith("--"):
        raise ValueError("invalid option value")
    return value


def scheduler_scope(root: Path, cwd: Path, args: list[bytes]) -> dict[str, str]:
    result = {"checkout": "UNVERIFIED", "runner": "UNVERIFIED", "state": "UNVERIFIED"}
    try:
        result["checkout"] = "SAME_PATH" if cwd.resolve(strict=True) == root else "DIFFERENT"
        result["runner"] = canonical_match(cwd, option(args, b"--runner", RUNNER), root / RUNNER)
        result["state"] = canonical_match(cwd, option(args, b"--state", STATE), root / STATE)
    except (OSError, ValueError, RuntimeError):
        pass
    return result


def invocation_tail(args: list[bytes]) -> list[bytes] | None:
    """A mere mention in a shell command remains a candidate, not an observed invocation."""
    for i in range(1, min(3, len(args))):
        if not token_matches(args[i], SCRIPT):
            continue
        interpreter = os.path.basename(args[i - 1])
        if interpreter in (b"python", b"python3") or interpreter.startswith(b"python3."):
            return args[i + 1:]
    return None


def legacy_lock_absent(path: Path | None) -> bool:
    if path is None or not path.is_absolute():
        return False
    try:
        if path.parent.resolve(strict=True) != path.parent or not path.parent.is_dir():
            return False
        try:
            path.lstat()
        except FileNotFoundError:
            return path.parent.is_dir()
        return False
    except (OSError, ValueError, RuntimeError):
        return False


def scheduler_lease_status(gate: ResearchAdmission) -> str:
    """Observe the existing singleton, without inferring the holder PID."""
    try:
        gate._validate_directory()
        fd = gate._open_private("scheduler.lock", os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "HELD"
            return "IDLE_OBSERVED"
        finally:
            os.close(fd)
    except (OSError, ValueError, NotImplementedError):
        return "UNVERIFIED"


def scan(root: Path, proc: Path = Path("/proc")) -> dict[str, Any]:
    """Report known candidates and visible child relationships, never global absence."""
    schedulers: list[dict[str, Any]] = []
    jobs: list[int] = []
    parents: dict[int, int] = {}
    available = True
    unreadable = 0
    try:
        directories = list(proc.iterdir())
    except OSError:
        directories = []
        available = False
    for directory in directories:
        if not directory.name.isascii() or not directory.name.isdigit():
            continue
        pid = int(directory.name)
        try:
            start, parent = process_fields(directory)
            args = bounded_read(directory / "cmdline", 65536).rstrip(b"\0").split(b"\0")
            if process_fields(directory) != (start, parent):
                raise ValueError("process changed")
            parents[pid] = parent
        except (OSError, ValueError, RuntimeError):
            unreadable += 1
            continue
        if any(token_matches(arg, SCRIPT) for arg in args):
            row: dict[str, Any] = {
                "pid": pid, "start": start, "ppid": parent, "environment": "OTHER_OR_UNVERIFIED",
                "checkout": "UNVERIFIED", "runner": "UNVERIFIED", "state": "UNVERIFIED",
                "invocation_observed": False,
            }
            try:
                exe = os.fsencode((directory / "exe").readlink())
                cwd = (directory / "cwd").resolve(strict=True)
                tail = invocation_tail(args)
                if tail is not None:
                    row["invocation_observed"] = True
                    row["environment"] = environment(exe, args)
                    row.update(scheduler_scope(root, cwd, tail))
                if process_fields(directory) != (start, parent):
                    raise ValueError("identity changed")
            except (OSError, ValueError, RuntimeError):
                row.update(environment="OTHER_OR_UNVERIFIED", checkout="UNVERIFIED",
                           runner="UNVERIFIED", state="UNVERIFIED", invocation_observed=False)
            schedulers.append(row)
        elif any(token_matches(arg, script) for arg in args for script in RESEARCH_SCRIPTS) or (
            b"app.research.admission" in args and b"run" in args
        ):
            jobs.append(pid)
    for row in schedulers:
        row["visible_children"] = sorted(pid for pid, parent in parents.items() if parent == row["pid"])
        lineage = []
        parent = row["ppid"]
        while parent > 0 and parent not in lineage and len(lineage) < 5:
            lineage.append(parent)
            parent = parents.get(parent, 0)
        row["visible_ancestor_pids"] = lineage
    try:
        raw = bounded_read(root / "runtime/pids/phase562-scheduler.pid", 32).strip()
        tracked = int(raw) if raw.isdigit() and 1 < int(raw) <= 2**31 - 1 else None
    except (OSError, ValueError):
        tracked = None
    for row in schedulers:
        row["tracked_pid_match"] = row["pid"] == tracked
    same_state = sum(row["state"] == "SAME_INODE" for row in schedulers)
    return {
        "scan_available": available, "unreadable_or_changed_processes": unreadable,
        "schedulers": sorted(schedulers, key=lambda row: row["pid"]), "visible_job_pids": sorted(jobs),
        "same_state_candidates": same_state, "shared_state_conflict": same_state > 1,
        "managed_scheduler_lease": scheduler_lease_status(
            ResearchAdmission(root / "state/research-maintenance"),
        ),
        "multiple_scheduler_candidates": len(schedulers) > 1,
        "global_absence_verified": False, "stop_authorized": False, "restart_authorized": False,
    }


def tracked_conflict(root: Path, self_pid: int) -> bool:
    try:
        raw = bounded_read(root / "runtime/pids/phase562-scheduler.pid", 32).strip()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if not raw.isdigit() or not 1 < int(raw) <= 2**31 - 1:
        return True
    pid = int(raw)
    if pid == self_pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, ValueError, OverflowError):
        return True
    return True


def startup_blockers(root: Path, self_pid: int, *, bootstrap: bool = False) -> list[str]:
    report = scan(root)
    blockers = []
    try:
        raw = bounded_read(Path("/proc/self/stat"), 4096)
        if int(raw.split(b" ", 1)[0]) != self_pid:
            raise ValueError("PID namespace mismatch")
    except (OSError, ValueError):
        blockers.append("SELF_PID_UNVERIFIED")
    if not report["scan_available"]:
        blockers.append("PROC_SCAN_UNAVAILABLE")
    if tracked_conflict(root, self_pid):
        blockers.append("TRACKED_SCHEDULER_LIVE_OR_UNVERIFIED")
    if any(row["pid"] != self_pid for row in report["schedulers"]):
        blockers.append("VISIBLE_SCHEDULER_CONFLICT")
    if bootstrap and report["visible_job_pids"]:
        blockers.append("VISIBLE_RESEARCH_JOB")
    return blockers


def dependency_check() -> dict[str, Any]:
    """Import smoke test of this interpreter, not the configured pipeline as a whole."""
    missing = []
    for name in ("ccxt", "numpy", "sklearn", "pydantic_settings", "app.research.forward_oos_automation"):
        try:
            importlib.import_module(name)
        except Exception:
            missing.append(name)
    return {"imports_ok": not missing, "failed_imports": missing, "scope": "CURRENT_INTERPRETER_ONLY"}


def lease_probe(gate: ResearchAdmission, hold_seconds: int) -> int:
    """Dedicated diagnostic inode; never acquire or replace an actual job/scheduler lease."""
    try:
        gate._validate_directory()
        fd = gate._open_private(PROBE, os.O_RDWR | os.O_CREAT)
        try:
            info = os.fstat(fd)
            identity = [info.st_dev, info.st_ino]
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({"status": "BUSY", "identity": identity}), flush=True)
                return 0
            print(json.dumps({"status": "HELD", "identity": identity}), flush=True)
            if hold_seconds:
                time.sleep(hold_seconds)
            return 0
        finally:
            os.close(fd)
    except (OSError, ValueError, NotImplementedError):
        print(json.dumps({"status": "UNVERIFIED"}))
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "environment-check", "lease-probe"))
    parser.add_argument("--hold-seconds", type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.hold_seconds <= 60:
        parser.error("hold-seconds must be between 0 and 60")
    if args.command == "lease-probe":
        return lease_probe(ResearchAdmission(RESEARCH_GATE_DIR), args.hold_seconds)
    if args.command == "environment-check":
        result = dependency_check()
        print(json.dumps(result, sort_keys=True))
        return 0 if result["imports_ok"] else 1
    print(json.dumps(scan(ROOT), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
