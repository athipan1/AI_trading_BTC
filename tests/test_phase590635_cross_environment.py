from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from app.auto_trading.maintenance import ROOT
from app.research import cross_environment as cross
from app.research.admission import DEFERRED, ResearchAdmission
from app.research.daily_scheduler import DailyResearchScheduler
from scripts import run_phase562_termux_scheduler as entry


def fake_process(
    proc: Path, root: Path, pid: int, parent: int, executable: str, args: list[str],
) -> None:
    directory = proc / str(pid)
    directory.mkdir(parents=True)
    fields = ["S", str(parent), *(["0"] * 17), str(pid * 10)]
    (directory / "stat").write_text(f"{pid} (python) " + " ".join(fields))
    (directory / "cmdline").write_bytes(b"\0".join(os.fsencode(arg) for arg in args) + b"\0")
    (directory / "cwd").symlink_to(root, target_is_directory=True)
    (directory / "exe").symlink_to(executable)


def test_native_and_proot_same_state_and_visible_lineage(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    proc = tmp_path / "proc"
    for path in (root / cross.RUNNER, root / cross.STATE):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    pid_file = root / "runtime/pids/phase562-scheduler.pid"
    pid_file.parent.mkdir()
    pid_file.write_text("28546")
    prefix = "/data/data/com.termux/files/usr/bin/"
    fake_process(proc, root, 28546, 1, prefix + "python3.13", [
        "python", prefix + "python", cross.SCRIPT, "--runner", cross.RUNNER, "--state", cross.STATE,
    ])
    fake_process(proc, root, 19299, 2994, prefix + "proot", ["proot"])
    fake_process(proc, root, 2994, 1, prefix + "bash", ["bash"])
    fake_process(proc, root, 19326, 19299, prefix + "proot", [
        "/root/ai-trading-research-venv/bin/python", cross.SCRIPT,
        "--runner", str(root / cross.RUNNER), "--state", str(root / cross.STATE),
    ])
    fake_process(proc, root, 19400, 19326, prefix + "bash", ["bash", cross.RUNNER])
    result = cross.scan(root, proc)
    assert result["shared_state_conflict"] is True
    assert result["same_state_candidates"] == 2
    assert result["visible_job_pids"] == [19400]
    guest, native = result["schedulers"]
    assert guest["environment"] == "PROOT_OBSERVED"
    assert guest["visible_ancestor_pids"] == [19299, 2994, 1]
    assert guest["visible_children"] == [19400]
    assert guest["tracked_pid_match"] is False
    assert native["environment"] == "NATIVE_TERMUX"
    assert native["tracked_pid_match"] is True
    assert native["state"] == guest["state"] == "SAME_INODE"
    assert result["global_absence_verified"] is result["restart_authorized"] is False


def test_guest_only_path_and_token_mention_are_not_proven_scope(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    proc = tmp_path / "proc"
    fake_process(proc, root, 123, 1, "/data/data/com.termux/files/usr/bin/proot", [
        "/root/venv/bin/python", cross.SCRIPT, "--state", "/not-mounted/guest-state.json",
    ])
    fake_process(proc, root, 124, 1, "/bin/bash", ["bash", "other", cross.SCRIPT])
    result = cross.scan(root, proc)
    assert result["multiple_scheduler_candidates"]
    assert not result["shared_state_conflict"]
    assert result["schedulers"][0]["state"] == "UNVERIFIED"
    assert result["schedulers"][1]["invocation_observed"] is False
    assert result["global_absence_verified"] is False


def test_scan_missing_and_duplicate_options_fail_conservatively(tmp_path: Path) -> None:
    assert cross.scan(tmp_path, tmp_path / "missing")["scan_available"] is False
    with pytest.raises(ValueError):
        cross.option([b"--state", b"a", b"--state", b"b"], b"--state", cross.STATE)
    with pytest.raises(ValueError):
        cross.option([b"--state=x"], b"--state", cross.STATE)


def test_startup_conflict_blocks_even_when_scope_is_unverified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = {
        "scan_available": True, "schedulers": [{"pid": os.getpid() + 1}],
        "visible_job_pids": [54321],
    }
    monkeypatch.setattr(cross, "scan", lambda root: report)
    monkeypatch.setattr(cross, "tracked_conflict", lambda *args: False)
    blockers = cross.startup_blockers(tmp_path, os.getpid(), bootstrap=True)
    assert {"VISIBLE_SCHEDULER_CONFLICT", "VISIBLE_RESEARCH_JOB"} <= set(blockers)
    report["schedulers"] = [{"pid": os.getpid()}]
    report["visible_job_pids"] = []
    assert cross.startup_blockers(tmp_path, os.getpid()) == []


def test_probe_cross_process_contention_on_diagnostic_inode(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    gate.pause()
    fd = gate._open_private(cross.PROBE, os.O_RDWR | os.O_CREAT)
    command = [
        sys.executable, "-c",
        "from pathlib import Path; import sys; from app.research.cross_environment import lease_probe; "
        "from app.research.admission import ResearchAdmission; "
        "sys.exit(lease_probe(ResearchAdmission(Path(sys.argv[1])), 0))",
        str(gate.directory),
    ]
    try:
        info = os.fstat(fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        child = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=15, check=True)
        assert json.loads(child.stdout) == {"status": "BUSY", "identity": [info.st_dev, info.st_ino]}
        assert gate.report()["managed_admission_quiesced"] is True
        assert not (gate.directory / "scheduler.lock").exists()
    finally:
        os.close(fd)
    child = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=15, check=True)
    assert json.loads(child.stdout)["status"] == "HELD"
    assert gate.status() == "DRAIN"


def test_legacy_lock_absence_never_accepts_existing_or_relative(tmp_path: Path) -> None:
    lock = tmp_path / "legacy.lock"
    assert cross.legacy_lock_absent(lock)
    assert not cross.legacy_lock_absent(Path("legacy.lock"))
    lock.mkdir()
    assert not cross.legacy_lock_absent(lock)
    lock.rmdir()
    lock.symlink_to(tmp_path / "missing")
    assert not cross.legacy_lock_absent(lock)


@pytest.fixture
def bootstrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ResearchAdmission, Mock]:
    gate = ResearchAdmission(tmp_path / "state/research-maintenance")
    gate.pause()
    for path in (tmp_path / cross.RUNNER, tmp_path / cross.STATE):
        path.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / cross.RUNNER).write_text("")
    (tmp_path / cross.STATE).write_text(json.dumps({
        "schema_version": DailyResearchScheduler.STATE_SCHEMA_VERSION,
    }))
    args = argparse.Namespace(
        runner=str(tmp_path / cross.RUNNER), state=str(tmp_path / cross.STATE),
        timezone="Asia/Bangkok", hour=7, minute=10, poll_seconds=60, once=False,
        bootstrap_confirm=cross.CONFIRM, bootstrap_research_lock=tmp_path / "legacy.lock",
    )
    monkeypatch.setattr(entry, "ROOT", tmp_path)
    monkeypatch.setattr(entry, "RESEARCH_GATE_DIR", gate.directory)
    monkeypatch.setattr(entry, "parse_args", lambda: args)
    monkeypatch.setattr(entry.signal, "signal", lambda *args: None)
    monkeypatch.setattr(entry, "dependency_check", lambda: {"imports_ok": True})
    monkeypatch.setattr(entry, "startup_blockers", lambda *args, **kwargs: [])
    run = Mock()
    monkeypatch.setattr(DailyResearchScheduler, "run_forever", run)
    return gate, run


def test_bootstrap_refuses_live_scheduler(
    bootstrap: tuple[ResearchAdmission, Mock], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, run = bootstrap
    monkeypatch.setattr(entry, "startup_blockers", lambda *args, **kwargs: ["VISIBLE_SCHEDULER_CONFLICT"])
    assert entry.main() == DEFERRED
    run.assert_not_called()


def test_bootstrap_refuses_normal_or_legacy_lock(
    tmp_path: Path, bootstrap: tuple[ResearchAdmission, Mock],
) -> None:
    gate, run = bootstrap
    gate.resume()
    assert entry.main() == DEFERRED
    gate.pause()
    (tmp_path / "legacy.lock").mkdir()
    assert entry.main() == DEFERRED
    run.assert_not_called()


def test_bootstrap_drain_preserves_state_and_never_resumes(
    tmp_path: Path, bootstrap: tuple[ResearchAdmission, Mock],
) -> None:
    gate, run = bootstrap
    state = tmp_path / cross.STATE
    before = state.read_bytes()
    assert entry.main() == 0
    run.assert_called_once()
    assert state.read_bytes() == before
    assert gate.status() == "DRAIN"


def test_paused_scheduler_does_not_invoke_runner_or_write_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduler = DailyResearchScheduler()
    stop = Event()
    state = tmp_path / "state.json"
    run = Mock()
    monkeypatch.setattr(scheduler, "run_once", run)

    def denied() -> bool:
        stop.set()
        return False

    scheduler.run_forever(runner="runner.sh", state_path=state, stop=stop, can_run=denied)
    run.assert_not_called()
    assert not state.exists()


def test_bootstrap_missing_gate_does_not_initialize(
    tmp_path: Path, bootstrap: tuple[ResearchAdmission, Mock], monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, run = bootstrap
    directory = tmp_path / "missing-gate"
    monkeypatch.setattr(entry, "RESEARCH_GATE_DIR", directory)
    assert entry.main() == DEFERRED
    assert not directory.exists()
    run.assert_not_called()


def test_scheduler_lease_observation_does_not_create_lock(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    gate.pause()
    assert cross.scheduler_lease_status(gate) == "UNVERIFIED"
    assert not (gate.directory / "scheduler.lock").exists()
    with gate.scheduler_lease() as acquired:
        assert acquired
        assert cross.scheduler_lease_status(gate) == "HELD"
    assert cross.scheduler_lease_status(gate) == "IDLE_OBSERVED"
