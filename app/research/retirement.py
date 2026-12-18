"""Staged retirement of legacy research schedulers, independent of trading."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import select
import signal
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.auto_trading import pidfd
from app.auto_trading.maintenance import ROOT
from app.notifications.cutover import bounded_read, native_python
from app.research import ownership as owner
from app.research.admission import LEASE, RESEARCH_GATE_DIR, ResearchAdmission
from app.research.cross_environment import (
    STATE,
    invocation_tail,
    legacy_lock_absent,
    option,
    scan,
    tracked_conflict,
)
from app.research.daily_scheduler import DailyResearchScheduler

GUEST_SCOPE = "owner-retirement-guest-scope.json"
CONFIRMATIONS = {
    "prepare": "PREPARE_RESEARCH_RETIREMENT",
    "retire-native": "RETIRE_IDLE_NATIVE_SCHEDULER",
    "activate": "ACTIVATE_PROOT_AFTER_RETIREMENT",
    "accept": "ACCEPT_PROOT_OWNER_IN_DRAIN",
}
MAX_EVIDENCE_BYTES = 512 * 1024 * 1024
REQUIRED_FILES = (
    "btc_h1_2021_2026_gap_aware.json",
    "phase56_fresh_oos.json",
    "phase56_frozen_manifest.json",
    "phase562_forward_oos_checkpoint.json",
    "phase563_promotion_gate_manifest.json",
)
OPTIONAL_FILES = (
    "phase562_forward_oos.json",
    "phase565_evidence_integrity_state.json",
    "phase565_evidence_integrity.json",
    "phase563_promotion_gate.json",
    "phase568_oos_milestones.json",
    "phase566_oos_line_alert_state.json",
)
SCHEDULE = {
    b"--timezone": "Asia/Bangkok", b"--hour": "7", b"--minute": "10", b"--poll-seconds": "60",
}
PHASES = ("PREPARED", "ACTIVATED", "ACCEPTED")


class Blocked(ValueError):
    """Fixed diagnostic without sensitive source data."""


def directory_identity(path: Path) -> list[int]:
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise Blocked("NONCANONICAL_DIRECTORY")
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise Blocked("DIRECTORY_UNVERIFIED")
    return [info.st_dev, info.st_ino]


def scope_binding(root: Path, research: Path, lock: Path) -> dict[str, Any]:
    if not lock.is_absolute() or lock.name in ("", ".", "..") or len(os.fsencode(lock.name)) > 255:
        raise Blocked("LEGACY_LOCK_SCOPE_UNVERIFIED")
    return {
        "checkout": directory_identity(root),
        "research": directory_identity(research),
        "lock_parent": directory_identity(lock.parent),
        "lock_name": lock.name,
    }


def save_guest_scope(
    gate: ResearchAdmission, root: Path, research: Path, lock: Path, pipeline_python: str,
) -> dict[str, Any]:
    if not owner.selected_interpreter() or pipeline_python != owner.INTERPRETER:
        raise Blocked("GUEST_PIPELINE_INTERPRETER_UNVERIFIED")
    scope = scope_binding(root, research, lock)
    with gate._lock():
        if gate._read_mode() != "DRAIN" or not owner.no_pending_handoff(gate):
            raise Blocked("RESEARCH_DRAIN_REQUIRED")
        phase = owner.retirement_phase(gate)
        if phase not in ("NONE", "PREPARED", "ACTIVATED"):
            raise Blocked("GUEST_SCOPE_STAGE_UNSUPPORTED")
        if phase != "NONE" and record(gate)["scope"] != scope:
            raise Blocked("GUEST_SCOPE_CHANGED")
        owner.write_record(gate, GUEST_SCOPE, {
            "schema_version": 1, "boot_id": owner.boot_identity(),
            "at": datetime.now(UTC).isoformat(), "scope": scope,
        })
    return scope


def verified_guest_scope(gate: ResearchAdmission, scope: dict[str, Any]) -> None:
    row = owner.read_record(gate, GUEST_SCOPE)
    stamp = datetime.fromisoformat(row["at"])
    if (
        type(row.get("schema_version")) is not int or row["schema_version"] != 1
        or row.get("boot_id") != owner.boot_identity() or row.get("scope") != scope
        or stamp.tzinfo is None or not 0 <= (datetime.now(UTC) - stamp).total_seconds() <= 86400
    ):
        raise Blocked("GUEST_SCOPE_MISMATCH_OR_STALE")


def record(gate: ResearchAdmission) -> dict[str, Any]:
    row = owner.read_record(gate, owner.RETIREMENT)
    refs, snapshot, scope = row.get("references"), row.get("snapshot"), row.get("scope")
    if (
        type(row.get("schema_version")) is not int or row["schema_version"] != 1
        or row.get("phase") not in PHASES
        or (row["phase"] != "ACCEPTED" and row.get("boot_id") != owner.boot_identity())
        or not isinstance(refs, list) or not 1 <= len(refs) <= 32
        or not all(owner.valid_reference(ref) and ref.get("environment") in (
            "NATIVE_TERMUX", "PROOT_OBSERVED",
        ) for ref in refs)
        or len({ref["pid"] for ref in refs}) != len(refs)
        or not isinstance(scope, dict) or set(scope) != {"checkout", "research", "lock_parent", "lock_name"}
        or not isinstance(snapshot, dict)
        or set(snapshot) != {"scheduler", *REQUIRED_FILES, *OPTIONAL_FILES}
        or not all(
            (value is None and name in OPTIONAL_FILES) or (
                isinstance(value, str) and len(value) == 64
                and all(c in "0123456789abcdef" for c in value)
            )
            for name, value in snapshot.items()
        )
    ):
        raise Blocked("RETIREMENT_RECORD_UNVERIFIED")
    return row


def write_phase(gate: ResearchAdmission, row: dict[str, Any], phase: str) -> None:
    data = {**row, "phase": phase}
    if len(json.dumps(data).encode()) > 4096:
        raise Blocked("RETIREMENT_RECORD_TOO_LARGE")
    owner.write_record(gate, owner.RETIREMENT, data)


def file_signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def fingerprint(
    path: Path, *, optional: bool = False, scheduler: bool = False,
) -> tuple[str | None, dict[str, Any] | None]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if optional:
            return None, None
        raise
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        limit = 65536 if scheduler else MAX_EVIDENCE_BYTES
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise Blocked("EVIDENCE_FILE_UNVERIFIED")
        digest = hashlib.sha256()
        data = b""
        count = 0
        while chunk := stream.read(65536):
            count += len(chunk)
            if count > limit:
                raise Blocked("EVIDENCE_FILE_OVERSIZED")
            digest.update(chunk)
            if scheduler:
                data += chunk
        if (
            count != info.st_size or file_signature(os.fstat(stream.fileno())) != file_signature(info)
            or file_signature(path.lstat()) != file_signature(info)
        ):
            raise Blocked("EVIDENCE_FILE_CHANGED_DURING_READ")
    value = json.loads(data) if scheduler else None
    if scheduler and (
        not isinstance(value, dict)
        or value.get("schema_version") != DailyResearchScheduler.STATE_SCHEMA_VERSION
        or value.get("timezone") != "Asia/Bangkok" or value.get("scheduled_local_time") != "07:10"
    ):
        raise Blocked("SCHEDULER_STATE_UNVERIFIED")
    return digest.hexdigest(), value


def snapshot(root: Path, research: Path) -> tuple[dict[str, str | None], dict[str, Any]]:
    state_path = root / STATE
    if not legacy_lock_absent(state_path.with_suffix(state_path.suffix + ".tmp")):
        raise Blocked("SCHEDULER_TEMP_STATE_PRESENT")
    digest, state = fingerprint(state_path, scheduler=True)
    if state is None:
        raise Blocked("SCHEDULER_STATE_UNVERIFIED")
    result = {"scheduler": digest}
    for name in (*REQUIRED_FILES, *OPTIONAL_FILES):
        result[name], _ = fingerprint(research / name, optional=name in OPTIONAL_FILES)
    if not legacy_lock_absent(state_path.with_suffix(state_path.suffix + ".tmp")):
        raise Blocked("SCHEDULER_TEMP_STATE_PRESENT")
    return result, state


def schedule_idle(state: dict[str, Any], now: datetime) -> bool:
    scheduler = DailyResearchScheduler()
    local = scheduler.local_now(now)
    last = state.get("last_run_local_date")
    if last is not None and (
        not isinstance(last, str) or date.fromisoformat(last) > local.date()
    ):
        return False
    # Avoid initiating a retirement close to the next scheduled run.
    return not any(scheduler.should_run(now=t, state=state) for t in (now, now + timedelta(minutes=5)))


def default_schedule(pid: int) -> bool:
    args = bounded_read(Path("/proc") / str(pid) / "cmdline", 65536).rstrip(b"\0").split(b"\0")
    tail = invocation_tail(args)
    allowed = {*SCHEDULE, b"--runner", b"--state"}
    if tail is None or len(tail) % 2 or len(set(tail[::2])) != len(tail[::2]):
        return False
    if not set(tail[::2]) <= allowed:
        return False
    return all(option(tail, name, default) == default for name, default in SCHEDULE.items())


def idle_candidates(
    root: Path, refs: list[dict[str, Any]], *, allow_absent: bool,
) -> list[dict[str, Any]]:
    observed = scan(root)
    rows = observed["schedulers"]
    expected = {row["pid"]: row for row in refs}
    if (
        not observed["scan_available"] or observed["unreadable_or_changed_processes"] != 0
        or observed["visible_job_pids"] or any(row.get("visible_children") != [] for row in rows)
        or any(
            not owner.valid_reference(row) or expected.get(row["pid"], {}).get("start") != row["start"]
            or expected.get(row["pid"], {}).get("environment", row.get("environment"))
            != row.get("environment")
            or row.get("invocation_observed") is not True
            or row.get("environment") not in ("NATIVE_TERMUX", "PROOT_OBSERVED")
            or row.get("checkout") != "SAME_PATH"
            or row.get("runner") != "SAME_INODE" or row.get("state") != "SAME_INODE"
            or not default_schedule(row["pid"])
            for row in rows
        )
    ):
        raise Blocked("VISIBLE_RESEARCH_ACTIVITY_OR_IDENTITY_UNVERIFIED")
    present = {row["pid"] for row in rows}
    if any(
        pid not in present and (not allow_absent or not owner.pid_absent(pid))
        for pid in expected
    ):
        raise Blocked("CAPTURED_SCHEDULER_UNVERIFIED")
    return rows


@contextmanager
def idle_boundary(gate: ResearchAdmission, *, lock_scheduler: bool) -> Iterator[None]:
    with gate._lock(), ExitStack() as stack:
        if gate._read_mode() != "DRAIN" or not owner.no_pending_handoff(gate):
            raise Blocked("RESEARCH_DRAIN_REQUIRED")
        names = (LEASE, "scheduler.lock") if lock_scheduler else (LEASE,)
        for name in names:
            flags = os.O_RDWR | (os.O_CREAT if name == "scheduler.lock" else 0)
            fd = gate._open_private(name, flags)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def prepare(gate: ResearchAdmission, root: Path, research: Path, lock: Path) -> dict[str, Any]:
    with idle_boundary(gate, lock_scheduler=True):
        if owner.policy(gate) != "LEGACY" or owner.retirement_phase(gate) != "NONE":
            raise Blocked("RETIREMENT_ALREADY_SELECTED_OR_UNVERIFIED")
        scope = scope_binding(root, research, lock)
        verified_guest_scope(gate, scope)
        refs = owner.captured_refs(gate)
        rows = idle_candidates(root, refs, allow_absent=False)
        if not legacy_lock_absent(lock):
            raise Blocked("LEGACY_RUNNER_LOCK_PRESENT")
        baseline, state = snapshot(root, research)
        if not schedule_idle(state, datetime.now(UTC)):
            raise Blocked("SCHEDULER_DUE_OR_NEAR_SCHEDULE")
        current = idle_candidates(root, refs, allow_absent=False)
        if (
            {row["pid"]: row["environment"] for row in current}
            != {row["pid"]: row["environment"] for row in rows}
            or not legacy_lock_absent(lock)
            or snapshot(root, research)[0] != baseline
        ):
            raise Blocked("RETIREMENT_BASELINE_CHANGED")
        data = {
            "schema_version": 1, "boot_id": owner.boot_identity(),
            "references": [
                {key: row[key] for key in ("pid", "start", "environment")} for row in rows
            ],
            "scope": scope, "snapshot": baseline,
        }
        if len(json.dumps({**data, "phase": "PREPARED"}).encode()) > 4096:
            raise Blocked("RETIREMENT_RECORD_TOO_LARGE")
        if not schedule_idle(state, datetime.now(UTC)):
            raise Blocked("SCHEDULER_DUE_OR_NEAR_SCHEDULE")
        owner.write_record(gate, owner.RETIREMENT_REQUIRED, {"schema_version": 1})
        write_phase(gate, data, "PREPARED")
        return {"status": "PREPARED", "captured_schedulers": len(rows), "evidence_files": len(baseline)}


def verify_baseline(row: dict[str, Any], root: Path, research: Path, lock: Path) -> dict[str, Any]:
    if row["scope"] != scope_binding(root, research, lock) or not legacy_lock_absent(lock):
        raise Blocked("RESEARCH_SCOPE_OR_LOCK_CHANGED")
    current, state = snapshot(root, research)
    if current != row["snapshot"]:
        raise Blocked("RESEARCH_EVIDENCE_CHANGED")
    return state


def retire_native(gate: ResearchAdmission, root: Path, research: Path, lock: Path) -> dict[str, Any]:
    """Only a native Python scheduler, never a PRoot tracer or guest PID."""
    if not native_python(os.fsencode(Path("/proc/self/exe").readlink())):
        raise Blocked("NATIVE_TERMUX_REQUIRED")
    try:
        backend = pidfd.backend()
    except (OSError, NotImplementedError, AttributeError):
        raise Blocked("PIDFD_UNAVAILABLE") from None
    if backend.name != "PYTHON":
        compatibility = pidfd.probe()
        if compatibility.get("status") != "PASS" or compatibility.get("backend") != backend.name:
            raise Blocked("PIDFD_UNAVAILABLE")
    with idle_boundary(gate, lock_scheduler=True):
        row = record(gate)
        if row["phase"] != "PREPARED" or owner.policy(gate) != "LEGACY":
            raise Blocked("RETIREMENT_NOT_PREPARED")
        state = verify_baseline(row, root, research, lock)
        if not schedule_idle(state, datetime.now(UTC)):
            raise Blocked("SCHEDULER_DUE_OR_NEAR_SCHEDULE")
        rows = idle_candidates(root, row["references"], allow_absent=True)
        native = [candidate for candidate in rows if candidate["environment"] == "NATIVE_TERMUX"]
        if not native:
            return {"status": "NO_VISIBLE_NATIVE_TARGET", "guest_retirement_required": bool(rows)}
        if len(native) != 1:
            raise Blocked("NATIVE_TARGET_AMBIGUOUS")
        target = native[0]
        expected = next(ref for ref in row["references"] if ref["pid"] == target["pid"])
        if expected["environment"] != "NATIVE_TERMUX" or target.get("tracked_pid_match") is not True:
            raise Blocked("NATIVE_TARGET_CHANGED")
        fd = backend.open(target["pid"], 0)
        try:
            current = idle_candidates(root, row["references"], allow_absent=True)
            if target not in current or not native_python(os.fsencode(
                (Path("/proc") / str(target["pid"]) / "exe").readlink(),
            )):
                raise Blocked("NATIVE_TARGET_CHANGED")
            state = verify_baseline(row, root, research, lock)
            if not schedule_idle(state, datetime.now(UTC)):
                raise Blocked("SCHEDULER_DUE_OR_NEAR_SCHEDULE")
            if target not in idle_candidates(root, row["references"], allow_absent=True):
                raise Blocked("NATIVE_TARGET_CHANGED")
            # Sleep is only additional evidence, not a cooperative safe-point acknowledgment.
            raw = bounded_read(Path("/proc") / str(target["pid"]) / "stat", 4096)
            fields = raw[raw.rfind(b")") + 1:].split()
            if len(fields) < 20 or fields[0] != b"S" or fields[19] != target["start"].encode("ascii"):
                raise Blocked("NATIVE_TARGET_NOT_SLEEPING")
            backend.send(fd, signal.SIGTERM)
            poller = select.poll()
            poller.register(fd, select.POLLIN)
            if not poller.poll(10000) or not owner.pid_absent(target["pid"]):
                raise Blocked("NATIVE_EXIT_NOT_PROVEN")
        finally:
            os.close(fd)
        verify_baseline(row, root, research, lock)
        remaining = idle_candidates(root, row["references"], allow_absent=True)
        return {
            "status": "NATIVE_EXIT_OBSERVED", "pid": target["pid"],
            "guest_retirement_required": bool(remaining),
        }


def review(gate: ResearchAdmission, root: Path, research: Path, lock: Path) -> dict[str, Any]:
    """Read-only state comparison under idle locks; never issues a stop permit."""
    with idle_boundary(gate, lock_scheduler=True):
        row = record(gate)
        if row["phase"] != "PREPARED" or owner.policy(gate) != "LEGACY":
            raise Blocked("RETIREMENT_NOT_PREPARED")
        state = verify_baseline(row, root, research, lock)
        rows = idle_candidates(root, row["references"], allow_absent=True)
        if not schedule_idle(state, datetime.now(UTC)):
            raise Blocked("SCHEDULER_DUE_OR_NEAR_SCHEDULE")
        return {
            "status": "BASELINE_MATCHED", "schedule_not_due": True,
            "visible_legacy": [
                {key: candidate[key] for key in ("pid", "start", "environment")} for candidate in rows
            ],
            "captured_absence_observed": not rows,
        }


def activate(gate: ResearchAdmission, root: Path, research: Path, lock: Path) -> dict[str, Any]:
    row = record(gate)
    mode = owner.policy(gate)
    if row["phase"] != "PREPARED" or mode not in ("LEGACY", "PROOT_ONLY"):
        raise Blocked("RETIREMENT_NOT_PREPARED")
    # A previous attempt may have committed the policy before persisting ACTIVATED.
    with owner.selection_boundary(gate, root, lock, expected_policy=mode, refs=row["references"]):
        if record(gate) != row:
            raise Blocked("RETIREMENT_RECORD_CHANGED")
        if idle_candidates(root, row["references"], allow_absent=True):
            raise Blocked("LEGACY_SCHEDULER_STILL_VISIBLE")
        verify_baseline(row, root, research, lock)
        if idle_candidates(root, row["references"], allow_absent=True) or tracked_conflict(root, os.getpid()):
            raise Blocked("LEGACY_SCOPE_CHANGED")
        if mode == "LEGACY":
            owner.commit_proot(gate)
        write_phase(gate, row, "ACTIVATED")
    return {"status": "ACTIVATED", "policy": "PROOT_ONLY", "research_mode": "DRAIN"}


def runner_scope_matches(
    gate: ResearchAdmission, root: Path, *, bootstrap_lock: Path | None = None,
) -> bool:
    try:
        row = record(gate)
        if row["phase"] not in ("ACTIVATED", "ACCEPTED") or not owner.selected_interpreter():
            return False
        if (
            os.environ.get("PYTHON_BIN") != owner.INTERPRETER
            or Path(os.environ["REPO_DIR"]).resolve(strict=True) != root
        ):
            return False
        lock = Path(os.environ["LOCK_DIR"])
        if bootstrap_lock is not None and bootstrap_lock != lock:
            return False
        return scope_binding(root, Path(os.environ["RESEARCH_DIR"]), lock) == row["scope"]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, RecursionError):
        return False


def bootstrap_scope_allowed(gate: ResearchAdmission, root: Path, lock: Path | None) -> bool:
    if lock is None or owner.policy(gate) != "PROOT_ONLY" or not runner_scope_matches(
        gate, root, bootstrap_lock=lock,
    ):
        return False
    try:
        row = record(gate)
        if row["phase"] == "ACTIVATED":
            verify_baseline(row, root, Path(os.environ["RESEARCH_DIR"]), lock)
        return True
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return False


def accept(gate: ResearchAdmission, root: Path, research: Path, lock: Path) -> dict[str, Any]:
    with idle_boundary(gate, lock_scheduler=False):
        row = record(gate)
        if row["phase"] != "ACTIVATED" or owner.policy(gate) != "PROOT_ONLY":
            raise Blocked("RETIREMENT_NOT_ACTIVATED")
        if not all(owner.pid_absent(ref["pid"]) for ref in row["references"]):
            raise Blocked("LEGACY_PID_NOT_PROVEN_ABSENT")
        if tracked_conflict(root, os.getpid()):
            raise Blocked("TRACKED_LEGACY_PID_CONFLICT")
        first = owner.owner_report(gate, root)
        observed = scan(root)
        if (
            first["owner_observed"] is not True or not observed["scan_available"]
            or observed["unreadable_or_changed_processes"] != 0 or observed["visible_job_pids"]
            or len(observed["schedulers"]) != 1
            or observed["schedulers"][0]["pid"] != first.get("pid")
            or observed["schedulers"][0].get("visible_children") != []
        ):
            raise Blocked("NEW_OWNER_OR_QUIESCENCE_UNVERIFIED")
        verify_baseline(row, root, research, lock)
        last = owner.owner_report(gate, root)
        if last["owner_observed"] is not True or last.get("pid") != first.get("pid"):
            raise Blocked("OWNER_CHANGED_DURING_ACCEPTANCE")
        write_phase(gate, row, "ACCEPTED")
    return {"status": "ACCEPTED", "owner_pid": first["pid"], "research_mode": "DRAIN"}


def status(gate: ResearchAdmission, root: Path) -> dict[str, Any]:
    result = owner.owner_report(gate, root)
    try:
        row = record(gate)
        same_boot = row.get("boot_id") == owner.boot_identity()
        result["capture_same_boot"] = same_boot
        result["legacy_pids"] = [
            {"pid": ref["pid"], "environment": ref["environment"],
             "absent_observed": owner.pid_absent(ref["pid"]) if same_boot else None}
            for ref in row["references"]
        ]
        result["baseline_recorded"] = True
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        result["baseline_recorded"] = False
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("scope", "guest-scope", "status", "review", "bootstrap-check", *CONFIRMATIONS),
    )
    parser.add_argument("--research-dir", type=Path)
    parser.add_argument("--research-lock", type=Path)
    parser.add_argument("--pipeline-python", default="")
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    gate = ResearchAdmission(RESEARCH_GATE_DIR)
    try:
        if args.command == "status":
            result = status(gate, ROOT)
        else:
            research, lock = args.research_dir, args.research_lock
            if research is None or lock is None:
                raise Blocked("REVIEWED_RESEARCH_SCOPE_REQUIRED")
            if args.command in ("scope", "guest-scope"):
                try:
                    scope = scope_binding(ROOT, research, lock)
                except (OSError, ValueError, RuntimeError):
                    print(json.dumps({
                        "status": "SCOPE_UNVERIFIED", "research_dir": str(research),
                        "research_lock": str(lock), "stop_authorized": False,
                        "restart_authorized": False,
                    }, sort_keys=True))
                    return 1
                if args.command == "guest-scope":
                    save_guest_scope(gate, ROOT, research, lock, args.pipeline_python)
                result = {
                    "status": "GUEST_SCOPE_RECORDED" if args.command == "guest-scope" else "SCOPE_OBSERVED",
                    "scope": scope, "research_dir": str(research), "research_lock": str(lock),
                    "pipeline_interpreter_matches": args.pipeline_python == owner.INTERPRETER,
                    "legacy_lock_absent": legacy_lock_absent(lock),
                }
            elif args.command == "review":
                result = review(gate, ROOT, research, lock)
            elif args.command == "bootstrap-check":
                if not bootstrap_scope_allowed(gate, ROOT, lock):
                    raise Blocked("BOOTSTRAP_SCOPE_OR_BASELINE_UNVERIFIED")
                result = {"status": "BOOTSTRAP_SCOPE_MATCHED"}
            else:
                if args.confirm != CONFIRMATIONS[args.command]:
                    raise Blocked("EXPLICIT_CONFIRMATION_REQUIRED")
                actions = {
                    "prepare": prepare, "retire-native": retire_native,
                    "activate": activate, "accept": accept,
                }
                result = actions[args.command](gate, ROOT, research, lock)
        result.update(stop_authorized=False, restart_authorized=False)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(json.dumps({
            "status": "BLOCKED", "reason": str(exc) if isinstance(exc, Blocked) else "BOUNDARY_UNVERIFIED",
            "retirement_phase": owner.retirement_phase(gate), "stop_authorized": False,
            "restart_authorized": False,
        }, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
