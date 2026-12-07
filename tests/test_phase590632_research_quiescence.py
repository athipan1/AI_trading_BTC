from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest

from app.auto_trading.maintenance import ROOT
from app.research.admission import (
    DEFERRED,
    LEASE,
    PIPELINE,
    ResearchAdmission,
    check_inherited_lease,
    run_daily,
)
from app.research.daily_scheduler import DailyResearchScheduler


def test_status_does_not_initialize_and_pause_is_persistent(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    assert gate.report()["managed_job"] == "UNVERIFIED"
    assert not gate.directory.exists()
    gate.pause()
    report = ResearchAdmission(gate.directory).report()
    assert report["requested_mode"] == "DRAIN"
    assert report["managed_job"] == "IDLE"
    assert report["managed_admission_quiesced"] is True
    assert report["all_research_writers_verified"] is report["restart_authorized"] is False
    with gate.admit() as fd:
        assert fd is None
    gate.resume()
    with gate.admit() as fd:
        assert fd is not None


def test_pause_during_job_never_interrupts_and_resume_requires_idle(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    with gate.admit() as fd:
        assert fd is not None
        assert gate.report()["managed_job"] == "RUNNING"
        gate.pause()
        assert gate.report()["requested_mode"] == "DRAIN"
        assert gate.report()["managed_admission_quiesced"] is False
        with gate.admit() as denied:
            assert denied is None
        with pytest.raises(BlockingIOError):
            gate.resume()
        os.fstat(fd)
    assert gate.report()["managed_admission_quiesced"] is True


def test_duplicate_job_and_scheduler_leases_are_refused(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    with gate.scheduler_lease() as acquired:
        assert acquired
        with gate.scheduler_lease() as duplicate:
            assert not duplicate
        with gate.admit() as first:
            assert first is not None
            with gate.admit() as second:
                assert second is None
    with gate.scheduler_lease() as acquired:
        assert acquired


def test_existing_missing_mode_and_unsafe_lease_fail_closed(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    gate.directory.mkdir(mode=0o700)
    with gate.admit() as fd:
        assert fd is None
    gate.pause()
    gate.resume()
    (gate.directory / LEASE).chmod(0o644)
    with gate.admit() as fd:
        assert fd is None
    assert gate.report()["managed_admission_quiesced"] is False


def test_child_keeps_job_lease_after_parent_descriptor_closes(tmp_path: Path) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    child = None
    try:
        with gate.admit() as fd:
            assert fd is not None
            child = subprocess.Popen(
                [sys.executable, "-c", "import sys; sys.stdin.read()"],
                stdin=subprocess.PIPE, pass_fds=(fd,),
            )
        gate.pause()
        assert gate.report()["managed_job"] == "RUNNING"
        assert not gate.report()["managed_admission_quiesced"]
        child.communicate(timeout=10)
        assert child.returncode == 0
        assert gate.report()["managed_admission_quiesced"]
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait(timeout=10)


def test_inherited_descriptor_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    monkeypatch.delenv("BTC_RESEARCH_LEASE_FD", raising=False)
    assert not check_inherited_lease(gate)
    with gate.admit() as fd:
        assert fd is not None
        monkeypatch.setenv("BTC_RESEARCH_LEASE_FD", str(fd))
        assert check_inherited_lease(gate)
    assert not check_inherited_lease(gate)


def test_runner_executes_under_lease_and_deferred_runner_does_not_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = ResearchAdmission(tmp_path / "gate")
    pipeline = tmp_path / PIPELINE
    pipeline.parent.mkdir()
    # Actual bash -> Python subprocess must inherit the leased descriptor.
    pipeline.write_text(
        'exec "$TEST_PYTHON" -c "import os; os.fstat(int(os.environ[\'BTC_RESEARCH_LEASE_FD\'])); '
        "open('ran', 'w').close()\"\n",
    )
    monkeypatch.setenv("TEST_PYTHON", sys.executable)
    assert run_daily(gate, tmp_path) == 0
    marker = tmp_path / "ran"
    assert marker.exists()
    marker.unlink()
    gate.pause()
    assert run_daily(gate, tmp_path) == DEFERRED
    assert not marker.exists()


def test_daily_deferred_does_not_mark_day_or_write_state(tmp_path: Path) -> None:
    scheduler = DailyResearchScheduler()
    state = tmp_path / "state.json"
    now = datetime(2026, 12, 7, 5, 0, tzinfo=UTC)
    assert scheduler.run_once(
        runner="runner.sh", state_path=state, now=now, executor=lambda _: DEFERRED,
    ) == "DEFERRED"
    assert not state.exists()
    assert scheduler.run_once(
        runner="runner.sh", state_path=state, now=now, executor=lambda _: 0,
    ) == "SUCCESS"
    assert scheduler.load_state(state)["last_run_local_date"] == "2026-12-07"


def test_cooperative_stop_waits_for_iteration_to_return(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduler = DailyResearchScheduler()
    stop = Event()
    calls = []

    def iteration(**kwargs: object) -> str:
        calls.append("started")
        stop.set()
        calls.append("finished")
        return "SUCCESS"

    monkeypatch.setattr(scheduler, "run_once", iteration)
    scheduler.run_forever(runner="runner.sh", state_path=tmp_path / "state", stop=stop)
    assert calls == ["started", "finished"]


def test_daily_entrypoint_preserves_pipeline_and_legacy_lock_defers() -> None:
    wrapper = (ROOT / "scripts/run_phase562_daily.sh").read_text()
    pipeline = (ROOT / PIPELINE).read_text()
    assert 'exec "$PYTHON_BIN" -m app.research.admission run' in wrapper
    assert pipeline.index("check-lease") < pipeline.index('mkdir "$LOCK_DIR"')
    lock_failure = pipeline.split('if ! mkdir "$LOCK_DIR"', 1)[1].split("fi", 1)[0]
    assert "exit 75" in lock_failure
    assert "exit 0" not in lock_failure
