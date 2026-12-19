import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.auto_trading import futures_handoff as handoff
from app.auto_trading import futures_retirement as retirement
from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.offline_handoff import atomic_json, read_private_json
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BinanceFuturesTestnetBroker:
    directory = tmp_path / "state" / "maintenance"
    MaintenanceGate(directory).enable()
    broker = BinanceFuturesTestnetBroker("fake-key", "fake-secret")
    monkeypatch.setattr(retirement, "boot_identity", lambda: "test-boot")
    monkeypatch.setattr(handoff, "boot_identity", lambda: "test-boot")
    monkeypatch.setattr(handoff, "reference", lambda root: {"pid": 123, "start": "456"})
    monkeypatch.setattr(handoff, "inspect", lambda root, broker: {"flat_observed": True})
    atomic_json(directory, handoff.RECORD, {
        "schema_version": 1, "stage": "CAPTURED", "boot_id": "test-boot",
        "reference": {"pid": 123, "start": "456"}, "binding": credential_binding(broker),
        "captured_at": (datetime.now(UTC) - timedelta(days=2)).isoformat(),
    })
    return broker


def test_renew_expired(tmp_path: Path, setup: BinanceFuturesTestnetBroker) -> None:
    directory = tmp_path / "state" / "maintenance"
    old = read_private_json(directory, handoff.RECORD)
    assert retirement.run(tmp_path, setup, "renew")["stage"] == "CAPTURE_RENEWED"
    new = handoff.load(directory, setup)
    assert new["original_captured_at"] == old["captured_at"]
    assert new["reference"] == old["reference"]
    assert new["binding"] == old["binding"]


@pytest.mark.parametrize("change", ["identity", "flat", "credential", "boot"])
def test_renew_rejects_change(tmp_path: Path, setup: BinanceFuturesTestnetBroker,
                              monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    directory = tmp_path / "state" / "maintenance"
    old = read_private_json(directory, handoff.RECORD)
    if change == "identity":
        monkeypatch.setattr(handoff, "reference", lambda root: {"pid": 123, "start": "789"})
    elif change == "flat":
        monkeypatch.setattr(handoff, "inspect", lambda root, broker: {"flat_observed": False})
    elif change == "boot":
        monkeypatch.setattr(retirement, "boot_identity", lambda: "different")
    else:
        setup = BinanceFuturesTestnetBroker("other", "secret")
    assert retirement.run(tmp_path, setup, "renew")["stage"] == "BLOCKED"
    assert read_private_json(directory, handoff.RECORD) == old


def test_review_never_signals(tmp_path: Path, setup: BinanceFuturesTestnetBroker,
                              monkeypatch: pytest.MonkeyPatch) -> None:
    retirement.run(tmp_path, setup, "renew")
    backend = Mock(name="backend")
    backend.name = "PYTHON"
    backend.open.return_value = 42
    fd = os.open(os.devnull, os.O_RDONLY)
    backend.open.return_value = fd
    monkeypatch.setattr(retirement.pidfd, "probe", lambda: {"status": "PASS", "backend": "PYTHON"})
    monkeypatch.setattr(retirement.pidfd, "backend", lambda: backend)
    monkeypatch.setattr(retirement, "os", SimpleNamespace(close=os.close))
    result = retirement.run(tmp_path, setup, "review")
    assert result["stage"] == "RETIREMENT_REVIEW_REQUIRED"
    assert not result["stop_authorized"]
    assert not result["external_fence_verified"]
    backend.send.assert_not_called()
