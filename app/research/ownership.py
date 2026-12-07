"""Opt-in, cooperative PRoot research ownership. Never stops legacy processes."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.notifications.cutover import bounded_read, process_start

POLICY = "owner-policy.json"
REQUIRED = "owner-required.json"
HEARTBEAT = "owner-heartbeat.json"
OWNER_FD = "BTC_RESEARCH_OWNER_FD"
INTERPRETER = "/root/ai-trading-research-venv/bin/python"
PREFIX = "/root/ai-trading-research-venv"
SELECT_CONFIRM = "LEGACY_RESEARCH_OFFLINE_AND_LOCK_TESTED"
MAX_AGE = 180


def read_record(gate: MaintenanceGate, name: str) -> dict[str, Any]:
    gate._validate_directory()
    fd = gate._open_private(name, os.O_RDONLY)
    try:
        raw = os.read(fd, 4097)
    finally:
        os.close(fd)
    if len(raw) > 4096:
        raise ValueError("oversized ownership record")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("invalid ownership record")
    return result


def write_record(gate: MaintenanceGate, name: str, value: dict[str, Any]) -> None:
    gate._validate_directory()
    fd, path = tempfile.mkstemp(prefix=".owner-", dir=gate.directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, gate.directory / name)
        parent = os.open(gate.directory, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        Path(path).unlink(missing_ok=True)


def policy(gate: MaintenanceGate) -> str:
    try:
        value = read_record(gate, POLICY)
    except FileNotFoundError:
        # After selection, a lost policy must not reopen legacy admission.
        try:
            read_record(gate, REQUIRED)
        except FileNotFoundError:
            return "LEGACY"
        except (OSError, ValueError, RecursionError):
            return "UNVERIFIED"
        return "UNVERIFIED"
    except (OSError, ValueError, RecursionError):
        return "UNVERIFIED"
    return "PROOT_ONLY" if value == {
        "schema_version": 1, "owner": "PROOT_ONLY",
    } and type(value.get("schema_version")) is int else "UNVERIFIED"


def selected_interpreter() -> bool:
    """Exact guest venv invocation, not a security boundary against the same UID."""
    return sys.executable == INTERPRETER and sys.prefix == PREFIX


def scheduler_allowed(gate: MaintenanceGate, *, bootstrap: bool) -> bool:
    mode = policy(gate)
    return mode == "LEGACY" or (
        mode == "PROOT_ONLY" and bootstrap and selected_interpreter()
    )


def fd_identity(fd: int) -> list[int]:
    info = os.fstat(fd)
    return [info.st_dev, info.st_ino]


def inherited_owner(gate: MaintenanceGate) -> int | None:
    """Require the scheduler's inherited open-file-description lease."""
    if not selected_interpreter():
        return None
    try:
        raw = os.environ.get(OWNER_FD, "")
        if not raw.isascii() or not raw.isdigit() or len(raw) > 9 or int(raw) < 3:
            return None
        inherited = int(raw)
        fd = gate._open_private("scheduler.lock", os.O_RDWR)
        try:
            if fd_identity(fd) != fd_identity(inherited):
                return None
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # The supplied descriptor must itself be on the locked OFD.
                fcntl.flock(inherited, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return inherited
            return None
        finally:
            os.close(fd)
    except (OSError, ValueError, NotImplementedError):
        return None


def runner_allowed(gate: MaintenanceGate) -> bool:
    mode = policy(gate)
    return mode == "LEGACY" or (mode == "PROOT_ONLY" and inherited_owner(gate) is not None)


def publish_heartbeat(gate: MaintenanceGate, fd: int) -> None:
    """Called only by the scheduler holding its lifetime lease."""
    raw = bounded_read(Path("/proc/self/stat"), 4096)
    if int(raw.split(b" ", 1)[0]) != os.getpid():
        raise ValueError("owner PID unverified")
    write_record(gate, HEARTBEAT, {
        "schema_version": 1, "pid": os.getpid(), "start": process_start(raw).decode("ascii"),
        "lock_identity": fd_identity(fd), "at": datetime.now(UTC).isoformat(),
    })


def heartbeat_observation(gate: MaintenanceGate, now: datetime) -> dict[str, Any]:
    """Bounded read-only metadata for the dashboard; not live ownership proof."""
    result: dict[str, Any] = {"policy": policy(gate), "heartbeat": "UNVERIFIED"}
    if result["policy"] != "PROOT_ONLY":
        return result
    try:
        row = read_record(gate, HEARTBEAT)
        pid, start, identity = row.get("pid"), row.get("start"), row.get("lock_identity")
        if (
            type(row.get("schema_version")) is not int or row["schema_version"] != 1
            or type(pid) is not int or not 1 < pid <= 2**31 - 1
            or not isinstance(start, str) or not start.isascii() or not start.isdigit() or len(start) > 32
            or not isinstance(identity, list) or len(identity) != 2
            or any(type(n) is not int or n < 0 for n in identity)
            or not isinstance(row.get("at"), str) or len(row["at"]) > 64
        ):
            return result
        stamp = datetime.fromisoformat(row["at"])
        if stamp.tzinfo is None:
            return result
        age = (now - stamp).total_seconds()
        result.update(
            heartbeat="FRESH" if 0 <= age <= MAX_AGE else "STALE",
            heartbeat_at=stamp.astimezone(UTC).isoformat(), pid=pid,
        )
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        pass
    return result


def owner_report(gate: MaintenanceGate, root: Path) -> dict[str, Any]:
    """Native-host live observation. No automatic failover or global proof."""
    from app.research.cross_environment import scan

    result = heartbeat_observation(gate, datetime.now(UTC))
    result.update(owner_observed=False, all_research_writers_verified=False, restart_authorized=False)
    if result["heartbeat"] != "FRESH":
        return result
    try:
        row = read_record(gate, HEARTBEAT)
        if row.get("pid") != result.get("pid") or row.get("at") != result.get("heartbeat_at"):
            return result
        fd = gate._open_private("scheduler.lock", os.O_RDWR)
        try:
            if fd_identity(fd) != row.get("lock_identity"):
                return result
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                observed = scan(root)
                candidates = observed["schedulers"]
                result["owner_observed"] = bool(
                    observed["scan_available"] and len(candidates) == 1
                    and candidates[0]["pid"] == row["pid"]
                    and candidates[0]["start"] == row["start"]
                    and candidates[0]["environment"] == "PROOT_OBSERVED"
                    and candidates[0]["invocation_observed"] is True
                    and candidates[0]["checkout"] == "SAME_PATH"
                    and candidates[0]["runner"] == candidates[0]["state"] == "SAME_INODE"
                )
        finally:
            os.close(fd)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, RecursionError, NotImplementedError):
        pass
    return result


def select_proot(gate: MaintenanceGate, root: Path, legacy_lock: Path | None) -> None:
    """Commit policy only in an explicitly attested independent offline boundary."""
    from app.research.cross_environment import legacy_lock_absent, scan, tracked_conflict

    with gate._lock():
        if policy(gate) != "LEGACY" or gate._read_mode() != "DRAIN":
            raise ValueError("existing DRAIN and unconfigured ownership required")
        job = gate._open_private("job.lock", os.O_RDWR)
        try:
            fcntl.flock(job, fcntl.LOCK_EX | fcntl.LOCK_NB)
            scheduler = gate._open_private("scheduler.lock", os.O_RDWR | os.O_CREAT)
            try:
                fcntl.flock(scheduler, fcntl.LOCK_EX | fcntl.LOCK_NB)
                observed = scan(root)
                if (
                    not observed["scan_available"] or observed["schedulers"] or observed["visible_job_pids"]
                    or tracked_conflict(root, os.getpid()) or not legacy_lock_absent(legacy_lock)
                ):
                    raise ValueError("offline research boundary unverified")
                write_record(gate, REQUIRED, {"schema_version": 1})
                write_record(gate, POLICY, {"schema_version": 1, "owner": "PROOT_ONLY"})
            finally:
                os.close(scheduler)
        finally:
            os.close(job)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "native-policy", "select-proot"))
    parser.add_argument("--confirm", default="")
    parser.add_argument("--research-lock", type=Path)
    args = parser.parse_args()
    gate = MaintenanceGate(ROOT / "state/research-maintenance")
    if args.command == "native-policy":
        return {"LEGACY": 0, "PROOT_ONLY": 10, "UNVERIFIED": 1}[policy(gate)]
    try:
        if args.command == "select-proot":
            if args.confirm != SELECT_CONFIRM:
                raise ValueError("offline confirmation required")
            select_proot(gate, ROOT, args.research_lock)
        result = owner_report(gate, ROOT)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, RecursionError, NotImplementedError):
        print(json.dumps({"status": "BLOCKED", "restart_authorized": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
