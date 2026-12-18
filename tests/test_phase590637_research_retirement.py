from __future__ import annotations

import json
import os
import signal
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from app.research import admission
from app.research import cross_environment as cross
from app.research import ownership as owner
from app.research import retirement as retire
from app.research.admission import ResearchAdmission
from app.research.daily_scheduler import DailyResearchScheduler


def candidate(pid: int, environment: str) -> dict[str, Any]:
    return {
        "pid": pid, "start": str(pid * 2), "environment": environment,
        "invocation_observed": True, "checkout": "SAME_PATH", "runner": "SAME_INODE",
        "state": "SAME_INODE", "visible_children": [], "tracked_pid_match": environment == "NATIVE_TERMUX",
    }


@pytest.fixture
def boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    root = tmp_path
    research = root / "research"
    research.mkdir()
    lock = research / ".phase562_daily.lock"
    gate = ResearchAdmission(root / "state/research-maintenance")
    gate.pause()
    state = root / cross.STATE
    state.parent.mkdir()
    state.write_text(json.dumps({
        "schema_version": DailyResearchScheduler.STATE_SCHEMA_VERSION,
        "timezone": "Asia/Bangkok", "scheduled_local_time": "07:10",
        "last_run_local_date": "2026-12-07",
    }))
    for name in retire.REQUIRED_FILES:
        (research / name).write_text('{"evidence": "preserve"}')
    rows = [candidate(10001, "NATIVE_TERMUX"), candidate(10002, "PROOT_OBSERVED")]
    observed = {
        "scan_available": True, "schedulers": rows, "visible_job_pids": [],
        "unreadable_or_changed_processes": 0,
    }
    absent: set[int] = set()
    monkeypatch.setattr(owner, "boot_identity", lambda: "fixture-boot")
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    monkeypatch.setattr(owner, "pid_absent", lambda pid: pid in absent)
    monkeypatch.setattr(cross, "scan", lambda root: observed)
    monkeypatch.setattr(retire, "scan", lambda root: observed)
    monkeypatch.setattr(cross, "tracked_conflict", lambda *args: False)
    monkeypatch.setattr(retire, "tracked_conflict", lambda *args: False)
    monkeypatch.setattr(retire, "default_schedule", lambda pid: True)
    monkeypatch.setattr(retire, "schedule_idle", lambda *args: True)
    owner.capture_legacy(gate, root)
    retire.save_guest_scope(gate, root, research, lock, owner.INTERPRETER)
    for name, value in (
        ("REPO_DIR", str(root)), ("RESEARCH_DIR", str(research)), ("LOCK_DIR", str(lock)),
        ("PYTHON_BIN", owner.INTERPRETER),
    ):
        monkeypatch.setenv(name, value)
    return {
        "gate": gate, "root": root, "research": research, "lock": lock,
        "observed": observed, "absent": absent,
    }


def arguments(boundary: dict[str, Any]) -> tuple[ResearchAdmission, Path, Path, Path]:
    return tuple(boundary[key] for key in ("gate", "root", "research", "lock"))


def offline(boundary: dict[str, Any]) -> None:
    boundary["absent"].update(row["pid"] for row in boundary["observed"]["schedulers"])
    boundary["observed"]["schedulers"] = []


def test_prepare_keeps_state_and_fences_new_legacy_work(boundary: dict[str, Any]) -> None:
    gate, root, research, lock = arguments(boundary)
    before = retire.snapshot(root, research)[0]
    assert retire.prepare(gate, root, research, lock)["status"] == "PREPARED"
    assert retire.snapshot(root, research)[0] == before
    assert owner.policy(gate) == "LEGACY"
    assert owner.retirement_phase(gate) == "PREPARED"
    assert gate.status() == "DRAIN"
    assert not owner.runner_allowed(gate)
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is None
    with pytest.raises(ValueError, match="pending acceptance"):
        gate.resume()
    with pytest.raises(ValueError, match="unconfigured"):
        owner.capture_legacy(gate, root)
    offline(boundary)
    with pytest.raises(ValueError, match="staged retirement"):
        owner.select_proot(gate, root, lock)


def test_prepare_rejects_visible_jobs_children_and_due_schedule(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    observed = boundary["observed"]
    observed["visible_job_pids"] = [1234]
    with pytest.raises(retire.Blocked, match="ACTIVITY"):
        retire.prepare(gate, root, research, lock)
    observed["visible_job_pids"] = []
    observed["schedulers"][0]["visible_children"] = [1234]
    with pytest.raises(retire.Blocked, match="ACTIVITY"):
        retire.prepare(gate, root, research, lock)
    observed["schedulers"][0]["visible_children"] = []
    monkeypatch.setattr(retire, "schedule_idle", lambda *args: False)
    with pytest.raises(retire.Blocked, match="SCHEDULER_DUE"):
        retire.prepare(gate, root, research, lock)
    assert owner.retirement_phase(gate) == "NONE"


def test_prepare_requires_matching_guest_scope(boundary: dict[str, Any]) -> None:
    gate, root, research, lock = arguments(boundary)
    other = research / "other"
    other.mkdir()
    with pytest.raises(retire.Blocked, match="SCOPE_MISMATCH"):
        retire.prepare(gate, root, other, lock)
    assert owner.retirement_phase(gate) == "NONE"


def test_live_or_reused_captured_pids_and_changed_evidence_block_activation(
    boundary: dict[str, Any],
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    with pytest.raises(ValueError, match="offline"):
        retire.activate(gate, root, research, lock)
    offline(boundary)
    boundary["absent"].discard(10002)
    with pytest.raises(ValueError, match="offline"):
        retire.activate(gate, root, research, lock)
    boundary["absent"].add(10002)
    path = research / retire.REQUIRED_FILES[0]
    original = path.read_bytes()
    path.write_text("changed")
    with pytest.raises(retire.Blocked, match="EVIDENCE_CHANGED"):
        retire.activate(gate, root, research, lock)
    assert path.read_text() == "changed"
    assert owner.policy(gate) == "LEGACY"
    path.write_bytes(original)
    assert retire.activate(gate, root, research, lock)["status"] == "ACTIVATED"
    assert owner.retirement_phase(gate) == "ACTIVATED"


def test_accept_requires_live_owner_and_unchanged_baseline(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    offline(boundary)
    retire.activate(gate, root, research, lock)
    assert owner.scheduler_allowed(gate, bootstrap=True)
    assert not owner.runner_allowed(gate)
    with pytest.raises(ValueError, match="pending acceptance"):
        gate.resume()
    assert retire.bootstrap_scope_allowed(gate, root, lock)
    boundary["observed"]["schedulers"] = [candidate(10003, "PROOT_OBSERVED")]
    monkeypatch.setattr(owner, "owner_report", lambda *args: {"owner_observed": False})
    with pytest.raises(retire.Blocked, match="NEW_OWNER"):
        retire.accept(gate, root, research, lock)
    report = {"owner_observed": True, "pid": 10003}
    monkeypatch.setattr(owner, "owner_report", lambda *args: report)
    path = research / retire.OPTIONAL_FILES[0]
    path.write_text("unexpected new evidence")
    with pytest.raises(retire.Blocked, match="EVIDENCE_CHANGED"):
        retire.accept(gate, root, research, lock)
    path.unlink()
    assert retire.accept(gate, root, research, lock)["status"] == "ACCEPTED"
    assert gate.status() == "DRAIN"
    assert admission.configured_scope_allowed(gate, root)
    monkeypatch.setattr(admission, "owner_report", lambda *args: report)
    gate.resume()
    assert gate.status() == "NORMAL"
    monkeypatch.setenv("LOCK_DIR", str(research / "wrong.lock"))
    assert not admission.configured_scope_allowed(gate, root)


def test_interrupted_activation_is_retryable_without_reopening_legacy(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    offline(boundary)
    write = retire.write_phase
    monkeypatch.setattr(retire, "write_phase", Mock(side_effect=OSError("interrupted")))
    with pytest.raises(OSError):
        retire.activate(gate, root, research, lock)
    assert owner.policy(gate) == "PROOT_ONLY"
    assert owner.retirement_phase(gate) == "PREPARED"
    assert not owner.scheduler_allowed(gate, bootstrap=True)
    monkeypatch.setattr(retire, "write_phase", write)
    assert retire.activate(gate, root, research, lock)["status"] == "ACTIVATED"


def test_retirement_latch_refuses_missing_record(boundary: dict[str, Any]) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    (gate.directory / owner.RETIREMENT).unlink()
    assert owner.retirement_phase(gate) == "UNVERIFIED"
    assert not owner.scheduler_allowed(gate, bootstrap=True)
    with pytest.raises(ValueError, match="pending acceptance"):
        gate.resume()


def test_native_retirement_never_signals_proot(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    boundary["absent"].add(10001)
    boundary["observed"]["schedulers"] = [candidate(10002, "PROOT_OBSERVED")]
    monkeypatch.setattr(retire, "native_python", lambda path: True)
    open_pidfd = Mock()
    send = Mock()
    monkeypatch.setattr(os, "pidfd_open", open_pidfd, raising=False)
    monkeypatch.setattr(signal, "pidfd_send_signal", send, raising=False)
    result = retire.retire_native(gate, root, research, lock)
    assert result == {"status": "NO_VISIBLE_NATIVE_TARGET", "guest_retirement_required": True}
    open_pidfd.assert_not_called()
    send.assert_not_called()


def test_native_retirement_pidfd_only_and_recheck(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    monkeypatch.setattr(retire, "native_python", lambda path: True)
    original_readlink = Path.readlink

    def readlink(path: Path) -> Path:
        if str(path) == "/proc/10001/exe":
            return Path("/data/data/com.termux/files/usr/bin/python3.13")
        return original_readlink(path)

    monkeypatch.setattr(Path, "readlink", readlink)
    monkeypatch.setattr(retire, "bounded_read", lambda *args: (
        b"10001 (python) S 1 " + b"0 " * 17 + b"20002"
    ))
    open_pidfd = Mock(side_effect=lambda *args: os.open(os.devnull, os.O_RDONLY))
    monkeypatch.setattr(os, "pidfd_open", open_pidfd, raising=False)
    sent: list[tuple[int, int]] = []

    def send(fd: int, sig: int) -> None:
        sent.append((fd, sig))
        boundary["absent"].add(10001)
        boundary["observed"]["schedulers"] = [candidate(10002, "PROOT_OBSERVED")]

    monkeypatch.setattr(signal, "pidfd_send_signal", send, raising=False)
    poller = Mock()
    poller.poll.return_value = [(3, 1)]
    monkeypatch.setattr(retire.select, "poll", lambda: poller)
    result = retire.retire_native(gate, root, research, lock)
    assert result["status"] == "NATIVE_EXIT_OBSERVED"
    assert result["guest_retirement_required"] is True
    open_pidfd.assert_called_once_with(10001, 0)
    assert len(sent) == 1 and sent[0][1] == signal.SIGTERM
    assert owner.retirement_phase(gate) == "PREPARED"


def test_native_retirement_refuses_pidfd_unavailable(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    monkeypatch.setattr(retire, "native_python", lambda path: True)
    monkeypatch.setattr(os, "pidfd_open", None, raising=False)
    monkeypatch.setattr(retire.pidfd, "native_android", lambda: False)
    with pytest.raises(retire.Blocked, match="PIDFD_UNAVAILABLE"):
        retire.retire_native(gate, root, research, lock)


def test_real_schedule_not_due_and_five_minute_margin() -> None:
    state = {"last_run_local_date": None}
    assert retire.schedule_idle(state, datetime(2026, 12, 7, 0, 4, tzinfo=UTC))
    assert not retire.schedule_idle(state, datetime(2026, 12, 7, 0, 6, tzinfo=UTC))
    assert not retire.schedule_idle(state, datetime(2026, 12, 7, 11, 30, tzinfo=UTC))
    state["last_run_local_date"] = "2026-12-07"
    assert retire.schedule_idle(state, datetime(2026, 12, 7, 11, 30, tzinfo=UTC))


def test_snapshot_never_rewrites_existing_scheduler_temp_file(boundary: dict[str, Any]) -> None:
    _, root, research, _ = arguments(boundary)
    temporary = (root / cross.STATE).with_suffix(".json.tmp")
    temporary.write_text("preserve")
    with pytest.raises(retire.Blocked, match="TEMP_STATE"):
        retire.snapshot(root, research)
    assert temporary.read_text() == "preserve"


def test_native_policy_suppressed_while_prepared(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    monkeypatch.setattr(owner, "ROOT", root)
    monkeypatch.setattr("sys.argv", ["ownership", "native-policy"])
    assert owner.main() == 0
    retire.prepare(gate, root, research, lock)
    assert owner.main() == 1
    offline(boundary)
    retire.activate(gate, root, research, lock)
    assert owner.main() == 1


def test_native_retirement_refuses_unverified_android_fallback(
    boundary: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, root, research, lock = arguments(boundary)
    retire.prepare(gate, root, research, lock)
    monkeypatch.setattr(retire, "native_python", lambda path: True)
    opener, sender = Mock(), Mock()
    monkeypatch.setattr(retire.pidfd, "backend", lambda: retire.pidfd.Backend(
        "ANDROID_LIBC", opener, sender,
    ))
    monkeypatch.setattr(retire.pidfd, "probe", lambda: {"status": "UNVERIFIED"})
    with pytest.raises(retire.Blocked, match="PIDFD_UNAVAILABLE"):
        retire.retire_native(gate, root, research, lock)
    opener.assert_not_called()
    sender.assert_not_called()
