from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auto_trading import legacy_handoff, writer_lease
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.validation.phase41_trade import build_phase41_validation_router


def test_market_leases_are_exclusive_and_independent(tmp_path: Path) -> None:
    directory = tmp_path / "writers"
    assert writer_lease.lease_status("spot", directory) == "UNVERIFIED"
    assert not directory.exists()
    with writer_lease.writer_lease("spot", directory=directory) as acquired:
        assert acquired
        assert writer_lease.lease_status("spot", directory) == "HELD"
        with writer_lease.writer_lease("spot", directory=directory) as duplicate:
            assert not duplicate
        with writer_lease.writer_lease("futures", directory=directory) as futures:
            assert futures
    assert writer_lease.lease_status("spot", directory) == "IDLE_OBSERVED"
    assert (directory / "spot.lock").stat().st_mode & 0o777 == 0o600


def test_market_lease_contends_across_processes(tmp_path: Path) -> None:
    directory = tmp_path / "writers"
    command = [
        sys.executable, "-c",
        "import sys; from pathlib import Path; from app.auto_trading.writer_lease import writer_lease; "
        "lease=writer_lease('spot', directory=Path(sys.argv[1])); "
        "acquired=lease.__enter__(); lease.__exit__(None,None,None); sys.exit(0 if acquired else 2)",
        str(directory),
    ]
    with writer_lease.writer_lease("spot", directory=directory) as acquired:
        assert acquired
        assert subprocess.run(command, cwd=ROOT, timeout=15, check=False).returncode == 2
    assert subprocess.run(command, cwd=ROOT, timeout=15, check=False).returncode == 0


def test_unsafe_file_and_body_failure_do_not_leak_lease(tmp_path: Path) -> None:
    directory = tmp_path / "writers"
    with pytest.raises(RuntimeError, match="body failure"):
        with writer_lease.writer_lease("spot", directory=directory) as acquired:
            assert acquired
            raise RuntimeError("body failure")
    assert writer_lease.lease_status("spot", directory) == "IDLE_OBSERVED"
    path = directory / "spot.lock"
    path.chmod(0o644)
    with writer_lease.writer_lease("spot", directory=directory) as acquired:
        assert not acquired
    assert writer_lease.lease_status("spot", directory) == "UNVERIFIED"
    path.unlink()
    target = tmp_path / "canary"
    target.write_text("unchanged")
    path.symlink_to(target)
    with writer_lease.writer_lease("spot", directory=directory) as acquired:
        assert not acquired
    assert target.read_text() == "unchanged"


def test_tracked_legacy_pid_prevents_duplicate_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "runtime/pids"
    directory.mkdir(parents=True)
    path = directory / "spot-auto.pid"
    path.write_text("98765")
    calls = []

    def probe(pid: int, sig: int) -> None:
        calls.append((pid, sig))

    monkeypatch.setattr(writer_lease.os, "kill", probe)
    assert writer_lease.tracked_pid_conflict(tmp_path, "spot-auto")
    assert calls == [(98765, 0)]
    path.write_text(str(os.getpid()))
    assert not writer_lease.tracked_pid_conflict(tmp_path, "spot-auto")
    path.write_text("-1")
    assert writer_lease.tracked_pid_conflict(tmp_path, "spot-auto")


def test_singleton_observation_is_bound_to_pid_and_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "writers"
    monkeypatch.setattr(writer_lease, "ROOT", tmp_path)
    monkeypatch.setattr(writer_lease, "WRITER_DIR", directory)

    @writer_lease.singleton("spot-auto")
    def run() -> None:
        owner = json.loads((directory / "spot-auto-owner.json").read_text())
        assert writer_lease.owner_observed(directory, "spot-auto", os.getpid(), owner["start"])
        assert not writer_lease.owner_observed(directory, "spot-auto", os.getpid(), "wrong")
        with pytest.raises(SystemExit, match="singleton"):
            run()

    run()
    owner = json.loads((directory / "spot-auto-owner.json").read_text())
    assert not writer_lease.owner_observed(directory, "spot-auto", os.getpid(), owner["start"])


def test_manual_entry_is_blocked_during_drain(tmp_path: Path) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    with pytest.raises(writer_lease.WriterBusy, match="entry blocked"):
        with writer_lease.required_entry(gate=gate):
            pytest.fail("entry was admitted")
    gate.resume()
    with writer_lease.required_entry(gate=gate):
        assert gate.status() == "BUSY"


def test_validation_api_serializes_writes_but_keeps_exit_available_in_drain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "writers"
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    monkeypatch.setattr(writer_lease, "WRITER_DIR", directory)
    monkeypatch.setattr(writer_lease, "GATE_DIR", gate.directory)
    service = Mock()
    service.entry.return_value = {"entry": True}
    service.exit.return_value = {"exit": True}
    service.sample.return_value = {"sample": True}
    app = FastAPI()
    app.include_router(build_phase41_validation_router(service_factory=lambda: service, enabled=True))
    client = TestClient(app)
    body = {"confirm": "test"}
    assert client.post("/validation/phase41/entry", json=body).status_code == 409
    service.entry.assert_not_called()
    assert client.post("/validation/phase41/exit", json=body).json() == {"exit": True}
    with writer_lease.writer_lease("spot", directory=directory) as acquired:
        assert acquired
        assert client.post("/validation/phase41/sample", json=body).status_code == 409
    service.sample.assert_not_called()
    gate.resume()
    assert client.post("/validation/phase41/entry", json=body).json() == {"entry": True}


def test_credentials_compare_never_returns_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    key, secret = legacy_handoff.SPOT_KEYS
    monkeypatch.setenv(key, "key-canary")
    monkeypatch.setenv(secret, "secret-canary")
    raw = f"{key}=key-canary\0{secret}=secret-canary\0".encode()
    assert legacy_handoff.credentials_match(raw, (key, secret)) == "MATCH"
    changed = raw.replace(b"secret-canary", b"different")
    assert legacy_handoff.credentials_match(changed, (key, secret)) == "MISMATCH"
    assert legacy_handoff.credentials_match(raw + raw, (key, secret)) == "UNVERIFIED"
    assert legacy_handoff.credentials_match(b"", (key, secret)) == "UNVERIFIED"


def test_inventory_review_is_get_only_and_never_infers_dust() -> None:
    broker = Mock()
    broker._request.return_value = {
        "balances": [{"asset": "BTC", "free": "0.00001000", "locked": "0.00000000"}],
        "uid": "do-not-project",
    }
    result = legacy_handoff.inventory_review(broker)
    assert result["status"] == "FREE_BTC"
    assert result["btc_free"] == "0.00001000"
    assert "do-not-project" not in json.dumps(result)
    broker._request.assert_called_once_with("GET", "/api/v3/account", signed=True)
    broker._request.return_value = {"balances": [{"asset": "BTC", "free": "NaN", "locked": "0"}]}
    assert legacy_handoff.inventory_review(broker)["status"] == "UNVERIFIED"


def test_handoff_evidence_never_authorizes_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def observed(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"identity": "TRACKED_PROCESS_OBSERVED", "writer_lease_observed": True,
                "initial_credentials": "MATCH"}

    monkeypatch.setattr(legacy_handoff, "process_evidence", observed)
    result = legacy_handoff.handoff_observation(tmp_path, tmp_path / "proc")
    assert result["all_trading_writers_verified"] is False
    assert result["account_identity_verified"] is False
    assert result["termination_verified"] is False
    assert result["stop_authorized"] is result["restart_authorized"] is False
    assert result["validation_store"]["unresolved"] is None
    assert not list(tmp_path.iterdir())


def test_reference_observation_never_infers_exit_from_missing_proc(tmp_path: Path) -> None:
    assert legacy_handoff.reference_observation(tmp_path, 123, "42") == "UNVERIFIED"
    assert legacy_handoff.reference_observation(tmp_path, -1, "42") == "UNVERIFIED"


def test_runner_and_manual_entrypoint_wiring() -> None:
    for name, role, market in (
        ("run_binance_testnet_auto.py", "spot-auto", "spot"),
        ("run_binance_futures_testnet_short.py", "futures-short", "futures"),
        ("monitor_binance_testnet_positions.py", "spot-monitor", "spot"),
    ):
        source = (ROOT / "scripts" / name).read_text()
        assert f'@singleton("{role}")' in source
        assert f'with writer_lease("{market}") as acquired:' in source
    for name in (
        "run_binance_testnet_order.py", "manage_spot_testnet_protection.py",
        "reconcile_spot_testnet_protection.py", "quarantine_spot_testnet_orphan.py",
    ):
        assert 'with required_writer("spot"):' in (ROOT / "scripts" / name).read_text()
