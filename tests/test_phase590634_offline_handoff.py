from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from app.auto_trading import offline_handoff as handoff
from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.writer_lease import lease_status
from app.integrations.hermes3d.runtime_operations import MAINTENANCE_COUNT_KEYS
from app.research.admission import ResearchAdmission


def references() -> dict[str, Any]:
    return {
        name: {"pid": 10000 + i, "start": "123"}
        for i, name in enumerate(handoff.PROCESSES)
    }


def test_capture_is_private_and_bound_to_credentials_and_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = MaintenanceGate(tmp_path / "state/maintenance")
    gate.enable()
    refs = references()
    processes = {
        name: {**row, "identity": "TRACKED_PROCESS_OBSERVED", "initial_credentials": "MATCH"}
        for name, row in refs.items()
    }
    monkeypatch.setattr(handoff, "handoff_observation", lambda *args: {"processes": processes})
    monkeypatch.setattr(handoff, "default_invocation", lambda *args: True)
    monkeypatch.setattr(handoff, "boot_identity", lambda: "fake-boot")
    for name in (*handoff.SPOT_KEYS, *handoff.FUTURES_KEYS):
        monkeypatch.setenv(name, "secret-canary-" + name)
    result = handoff.capture(tmp_path, gate.directory)
    assert result["references"] == refs
    assert result["stop_authorized"] is result["restart_authorized"] is False
    assert "secret-canary" not in json.dumps(result)
    path = gate.directory / handoff.CAPTURE
    assert path.stat().st_mode & 0o777 == 0o600
    assert "secret-canary" not in path.read_text()
    assert handoff.load_capture(gate.directory) == refs
    monkeypatch.setattr(handoff, "boot_identity", lambda: "different-boot")
    with pytest.raises(handoff.Blocked, match="CAPTURE_INVALID"):
        handoff.load_capture(gate.directory)
    monkeypatch.setattr(handoff, "boot_identity", lambda: "fake-boot")
    monkeypatch.setenv(handoff.SPOT_KEYS[0], "different")
    with pytest.raises(handoff.Blocked, match="CREDENTIALS_CHANGED"):
        handoff.load_capture(gate.directory)


def test_live_pid_and_changed_pid_file_never_pass_offline_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = references()
    refs["spot-auto"]["pid"] = os.getpid()
    assert not handoff.pid_absent(os.getpid())
    monkeypatch.setattr(handoff, "pid_absent", lambda pid: pid != os.getpid())
    assert "PID_NOT_PROVEN_ABSENT:spot-auto" in handoff.offline_blockers(tmp_path, refs)
    directory = tmp_path / "runtime/pids"
    directory.mkdir(parents=True)
    (directory / "futures-short.pid").write_text("999")
    assert "PID_FILE_CHANGED:futures-short" in handoff.offline_blockers(tmp_path, refs)
    monkeypatch.setattr(handoff, "pid_absent", lambda pid: True)
    (directory / "futures-short.pid").write_text(str(refs["futures-short"]["pid"]))
    assert handoff.offline_blockers(tmp_path, refs) == []


def test_inventory_requires_exact_explicit_acceptance_and_zero_locked() -> None:
    exchange = {**dict.fromkeys(MAINTENANCE_COUNT_KEYS, 0), "spot_btc_inventory": True}
    inventory = {"status": "FREE_BTC", "btc_free": "1.00000000", "btc_locked": "0"}
    local = {"local_state_clear": True}
    integrity = {"orphaned_clear": True}
    validation = {"status": "OBSERVED", "unresolved": 0}

    def check(accepted: Decimal | None) -> list[str]:
        return handoff.flat_blockers(exchange, inventory, local, integrity, validation, accepted)

    assert check(None) == ["FREE_BTC_REVIEW_REQUIRED"]
    assert check(Decimal("1")) == []
    assert "FREE_BTC_CHANGED" in check(Decimal("1.0001"))
    inventory.update(status="LOCKED_BTC", btc_locked="0.0002")
    assert "SPOT_INVENTORY_LOCKED_OR_UNVERIFIED" in check(Decimal("1"))
    exchange["futures_positions"] = None
    local["local_state_clear"] = False
    assert {"EXCHANGE_NOT_FLAT_OR_UNVERIFIED", "LOCAL_STATE_NOT_CLEAR"} <= set(check(Decimal("1")))


@pytest.fixture
def ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[MaintenanceGate, ResearchAdmission, Path]:
    gate = MaintenanceGate(tmp_path / "state/maintenance")
    gate.enable()
    research = ResearchAdmission(tmp_path / "state/research-maintenance")
    research.pause()
    lock = tmp_path / "research.lock"
    monkeypatch.setattr(handoff, "load_capture", lambda *args: references())
    monkeypatch.setattr(handoff, "offline_blockers", lambda *args: [])
    monkeypatch.setattr(handoff, "visible_conflicts", lambda *args: [])
    monkeypatch.setattr(handoff, "config_supported", lambda *args: True)
    monkeypatch.setattr(handoff, "fresh_flat", lambda *args: [])
    return gate, research, lock


def test_active_or_unknown_legacy_process_never_launches(
    tmp_path: Path, ready: tuple[MaintenanceGate, ResearchAdmission, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, _, lock = ready
    launch = Mock()
    monkeypatch.setattr(handoff, "launch", launch)
    monkeypatch.setattr(handoff, "offline_blockers", lambda *args: ["PID_NOT_PROVEN_ABSENT:spot-auto"])
    result = handoff.execute(tmp_path, gate.directory, lock, None)
    assert result["status"] == "BLOCKED"
    assert not (gate.directory / handoff.PENDING).exists()
    launch.assert_not_called()


def test_exchange_change_before_start_never_launches(
    tmp_path: Path, ready: tuple[MaintenanceGate, ResearchAdmission, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, _, lock = ready
    launch = Mock()
    monkeypatch.setattr(handoff, "launch", launch)
    monkeypatch.setattr(handoff, "fresh_flat", lambda *args: ["EXCHANGE_NOT_FLAT_OR_UNVERIFIED"])
    result = handoff.execute(tmp_path, gate.directory, lock, None)
    assert result["status"] == "BLOCKED"
    assert not (gate.directory / handoff.PENDING).exists()
    launch.assert_not_called()


def test_start_transaction_holds_fences_then_verifies_without_resume(
    tmp_path: Path, ready: tuple[MaintenanceGate, ResearchAdmission, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, research, lock = ready
    calls = []

    def start(root: Path, name: str) -> int:
        assert (gate.directory / handoff.PENDING).exists()
        assert gate.status() == "BUSY"
        for market in ("spot", "futures"):
            assert lease_status(market, root / "state/trading-writers") == "HELD"
        calls.append(name)
        return 20000 + len(calls)

    def verify(root: Path, directory: Path, launched: dict[str, int]) -> bool:
        assert list(launched) == list(handoff.COMMANDS)
        assert gate.status() == "DRAIN"
        assert research.report()["managed_admission_quiesced"]
        with pytest.raises(ValueError, match="pending"):
            gate.resume()
        with pytest.raises(ValueError, match="pending"):
            research.resume()
        return True

    monkeypatch.setattr(handoff, "launch", start)
    monkeypatch.setattr(handoff, "post_start", verify)
    result = handoff.execute(tmp_path, gate.directory, lock, None)
    assert result["status"] == "STARTED_IN_DRAIN"
    assert calls == list(handoff.COMMANDS)
    assert not (gate.directory / handoff.PENDING).exists()
    assert gate.status() == research.status() == "DRAIN"
    assert handoff.read_private_json(gate.directory, handoff.RECEIPT)["status"] == "STARTED_IN_DRAIN"


def test_partial_launch_failure_leaves_pending_and_refuses_retry(
    tmp_path: Path, ready: tuple[MaintenanceGate, ResearchAdmission, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, research, lock = ready
    launch = Mock(side_effect=[20001, OSError("private failure")])
    monkeypatch.setattr(handoff, "launch", launch)
    result = handoff.execute(tmp_path, gate.directory, lock, None)
    assert result["status"] == "FAILED_REVIEW_REQUIRED"
    assert result["launched"] == {"spot-auto": 20001}
    assert "private failure" not in json.dumps(result)
    assert (gate.directory / handoff.PENDING).exists()
    assert handoff.execute(tmp_path, gate.directory, lock, None)["status"] == "BLOCKED"
    assert launch.call_count == 2
    with pytest.raises(ValueError, match="pending"):
        gate.resume()
    with pytest.raises(ValueError, match="pending"):
        research.resume()
    native = Mock()
    monkeypatch.setattr(handoff.subprocess, "run", native)
    with pytest.raises(handoff.Blocked, match="PENDING"):
        handoff.native_start(tmp_path, gate.directory)
    native.assert_not_called()


def test_post_start_failure_remains_pending(
    tmp_path: Path, ready: tuple[MaintenanceGate, ResearchAdmission, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate, _, lock = ready
    monkeypatch.setattr(handoff, "launch", Mock(side_effect=[20001, 20002, 20003]))
    monkeypatch.setattr(handoff, "post_start", lambda *args: False)
    result = handoff.execute(tmp_path, gate.directory, lock, None)
    assert result["status"] == "FAILED_REVIEW_REQUIRED"
    assert result["blockers"] == ["POST_START_ADOPTION_UNVERIFIED"]
    assert (gate.directory / handoff.PENDING).exists()
    assert gate.status() == "DRAIN"


def test_launch_fixed_argv_preserves_logs_and_writes_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    logs = tmp_path / "runtime/logs"
    logs.mkdir(parents=True)
    path = logs / "spot-auto.log"
    path.write_text("old log\n")
    popen = Mock(return_value=Mock(pid=20001))
    monkeypatch.setattr(handoff.subprocess, "Popen", popen)
    assert handoff.launch(tmp_path, "spot-auto") == 20001
    assert popen.call_args.args[0][1:] == list(handoff.COMMANDS["spot-auto"])
    assert popen.call_args.kwargs["start_new_session"] is True
    assert path.read_text() == "old log\n"
    assert (tmp_path / "runtime/pids/spot-auto.pid").read_text() == "20001\n"


def test_cli_requires_explicit_offline_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["offline_handoff", "start-offline"])
    execute = Mock()
    monkeypatch.setattr(handoff, "execute", execute)
    assert handoff.main() == 1
    execute.assert_not_called()
