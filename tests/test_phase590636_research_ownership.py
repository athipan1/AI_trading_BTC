from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.auto_trading.maintenance import ROOT
from app.integrations.hermes3d.runtime_operations import runtime_operations
from app.research import cross_environment as cross
from app.research import ownership as owner
from app.research.admission import DEFERRED, ResearchAdmission, run_daily


@pytest.fixture
def gate(tmp_path: Path) -> ResearchAdmission:
    result = ResearchAdmission(tmp_path / "state/research-maintenance")
    result.pause()
    return result


def select_fixture(gate: ResearchAdmission) -> None:
    owner.write_record(gate, owner.REQUIRED, {"schema_version": 1})
    owner.write_record(gate, owner.POLICY, {"schema_version": 1, "owner": "PROOT_ONLY"})


def candidate(pid: int, environment: str) -> dict[str, object]:
    return {
        "pid": pid, "start": "42", "environment": environment, "invocation_observed": True,
        "checkout": "SAME_PATH", "runner": "SAME_INODE", "state": "SAME_INODE",
    }


def test_legacy_compatibility_and_fail_closed_missing_selected_policy(gate: ResearchAdmission) -> None:
    assert owner.policy(gate) == "LEGACY"
    gate.resume()
    with gate.admit() as fd:
        assert fd is not None
    gate.pause()
    select_fixture(gate)
    (gate.directory / owner.POLICY).unlink()
    assert owner.policy(gate) == "UNVERIFIED"
    with pytest.raises(ValueError, match="ownership"):
        gate.resume()
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is None


def test_capture_and_policy_selection_refuse_live_legacy(
    gate: ResearchAdmission, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [candidate(19326, "PROOT_OBSERVED"), candidate(28546, "NATIVE_TERMUX")]
    observed = {"scan_available": True, "schedulers": rows, "visible_job_pids": []}
    monkeypatch.setattr(cross, "scan", lambda root: observed)
    monkeypatch.setattr(cross, "tracked_conflict", lambda *args: False)
    monkeypatch.setattr(owner, "boot_identity", lambda: "test-boot")
    result = owner.capture_legacy(gate, tmp_path)
    assert len(result["references"]) == 2
    assert result["stop_authorized"] is False
    assert owner.policy(gate) == "LEGACY"
    lock = tmp_path / "legacy.lock"
    monkeypatch.setattr(owner, "pid_absent", lambda pid: False)
    with pytest.raises(ValueError, match="offline"):
        owner.select_proot(gate, tmp_path, lock)
    observed["schedulers"] = []
    with pytest.raises(ValueError, match="offline"):
        owner.select_proot(gate, tmp_path, lock)
    monkeypatch.setattr(owner, "pid_absent", lambda pid: True)
    lock.mkdir()
    with pytest.raises(ValueError, match="offline"):
        owner.select_proot(gate, tmp_path, lock)
    lock.rmdir()
    owner.select_proot(gate, tmp_path, lock)
    assert owner.policy(gate) == "PROOT_ONLY"
    assert gate.status() == "DRAIN"


def test_policy_requires_existing_capture(gate: ResearchAdmission, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        owner.select_proot(gate, tmp_path, tmp_path / "legacy.lock")
    assert owner.policy(gate) == "LEGACY"


def test_policy_rejects_native_and_unowned_runner(
    gate: ResearchAdmission, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: False)
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is None
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate.scheduler_descriptor() as fd:
        assert fd is None
    with pytest.raises(ValueError, match="ownership"):
        gate.resume()
    # Simulate an already-normal gate to prove runner policy is independent.
    with gate._lock():
        gate._write_mode("NORMAL")
    assert run_daily(gate, tmp_path) == DEFERRED
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        assert run_daily(gate, tmp_path) == DEFERRED


def test_inherited_descriptor_not_just_same_inode(
    gate: ResearchAdmission, monkeypatch: pytest.MonkeyPatch,
) -> None:
    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        unrelated = gate._open_private("scheduler.lock", os.O_RDWR)
        try:
            monkeypatch.setenv(owner.OWNER_FD, str(unrelated))
            assert owner.inherited_owner(gate) is None
            monkeypatch.setenv(owner.OWNER_FD, str(fd))
            assert owner.inherited_owner(gate) == fd
            with gate._lock():
                gate._write_mode("NORMAL")
            with gate.admit() as admitted:
                assert admitted is not None
            with gate.scheduler_descriptor(bootstrap=True) as duplicate:
                assert duplicate is None
        finally:
            os.close(unrelated)
    assert owner.inherited_owner(gate) is None


def test_real_bash_python_inherits_owner_and_runner_lease(
    gate: ResearchAdmission, monkeypatch: pytest.MonkeyPatch,
) -> None:
    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate._lock():
        gate._write_mode("NORMAL")
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        child = (
            "import sys; from pathlib import Path; from app.research import ownership as o; "
            "from app.research.admission import ResearchAdmission; "
            "o.selected_interpreter=lambda: True; "
            "g=ResearchAdmission(Path(sys.argv[1])); "
            "a=g.admit(); job=a.__enter__(); "
            "assert job is not None; a.__exit__(None,None,None)"
        )
        env = {**os.environ, owner.OWNER_FD: str(fd), "PYTHONPATH": str(ROOT)}
        subprocess.run(
            ["bash", "-c", 'exec "$@"', "bash", sys.executable, "-c", child, str(gate.directory)],
            cwd=ROOT, env=env, pass_fds=(fd,), check=True, timeout=15,
        )


def test_live_owner_observation_requires_fresh_pid_and_lease(
    gate: ResearchAdmission, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        owner.publish_heartbeat(gate, fd)
        record = owner.read_record(gate, owner.HEARTBEAT)
        row = {**candidate(os.getpid(), "PROOT_OBSERVED"), "start": record["start"]}
        observed = {"scan_available": True, "schedulers": [row]}
        monkeypatch.setattr(cross, "scan", lambda root: observed)
        assert owner.owner_report(gate, tmp_path)["owner_observed"] is True
        gate.resume()
        assert gate.status() == "NORMAL"
        gate.pause()
        observed["schedulers"].append(candidate(28546, "NATIVE_TERMUX"))
        assert owner.owner_report(gate, tmp_path)["owner_observed"] is False
        with pytest.raises(ValueError, match="ownership"):
            gate.resume()
        observed["schedulers"] = [row]
        record["at"] = (datetime.now(UTC) - timedelta(seconds=181)).isoformat()
        owner.write_record(gate, owner.HEARTBEAT, record)
        assert owner.owner_report(gate, tmp_path)["heartbeat"] == "STALE"
        assert owner.owner_report(gate, tmp_path)["owner_observed"] is False
        owner.publish_heartbeat(gate, fd)
    assert owner.owner_report(gate, tmp_path)["owner_observed"] is False


def test_hermes_projection_is_read_only_and_not_live_proof(
    gate: ResearchAdmission, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        owner.publish_heartbeat(gate, fd)
        before = {p: p.read_bytes() for p in gate.directory.iterdir()}
        result = runtime_operations(
            tmp_path / "absent-hermes", maintenance_dir=gate.directory.parent / "maintenance",
        )
        projection = result["research_ownership"]
        assert projection["policy"] == "PROOT_ONLY"
        assert projection["heartbeat"] == "FRESH"
        assert projection["live_owner_verified"] is False
        assert "pid" not in projection
        assert "lock_identity" not in json.dumps(projection)
        assert {p: p.read_bytes() for p in gate.directory.iterdir()} == before


def test_native_launcher_has_external_owner_interlock() -> None:
    source = (ROOT / "scripts/btc-stack.sh").read_text()
    start = source.split("termux_start_research_scheduler() {", 1)[1].split("\n}\n", 1)[0]
    assert start.index("native-policy") < start.index("start_native phase562-scheduler")
    assert "native start suppressed" in start
    assert "EXTERNAL_OR_UNVERIFIED_OWNER" in source


def test_owned_daily_pipeline_inherits_both_descriptors(
    gate: ResearchAdmission, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.research.admission import PIPELINE

    select_fixture(gate)
    monkeypatch.setattr(owner, "selected_interpreter", lambda: True)
    with gate._lock():
        gate._write_mode("NORMAL")
    path = tmp_path / PIPELINE
    path.parent.mkdir(parents=True)
    path.write_text(
        'exec "$TEST_PYTHON" -c \'import os; '
        'os.fstat(int(os.environ["BTC_RESEARCH_OWNER_FD"])); '
        'os.fstat(int(os.environ["BTC_RESEARCH_LEASE_FD"])); '
        'open("ran", "w").close()\'\n',
    )
    monkeypatch.setenv("TEST_PYTHON", sys.executable)
    assert run_daily(gate, tmp_path) == DEFERRED
    with gate.scheduler_descriptor(bootstrap=True) as fd:
        assert fd is not None
        monkeypatch.setenv(owner.OWNER_FD, str(fd))
        assert run_daily(gate, tmp_path) == 0
    assert (tmp_path / "ran").exists()
