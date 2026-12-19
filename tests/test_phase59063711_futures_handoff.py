from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading import futures_handoff as handoff
from app.auto_trading.maintenance import MaintenanceGate
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> BinanceFuturesTestnetBroker:
    directory = tmp_path / "state" / "maintenance"
    MaintenanceGate(directory).enable()
    monkeypatch.setattr(handoff, "reference", lambda root: {"pid": 123, "start": "456"})
    monkeypatch.setattr(handoff, "inspect", lambda root, broker: {"flat_observed": True})
    monkeypatch.setattr(handoff, "boot_identity", lambda: "test-boot")
    monkeypatch.setattr(handoff, "offline_blockers", lambda root, refs: [])
    return BinanceFuturesTestnetBroker("fake-key", "fake-secret")


def test_capture_and_review(tmp_path: Path, setup: BinanceFuturesTestnetBroker) -> None:
    assert handoff.run(tmp_path, setup, "capture")["stage"] == "CAPTURED"
    result = handoff.run(tmp_path, setup, "review")
    assert result["stage"] == "OFFLINE_OBSERVED"
    assert not result["handoff_authorized"]
    assert not result["exclusive_ownership_verified"]
    assert not result["restart_authorized"]


def test_no_overwrite(tmp_path: Path, setup: BinanceFuturesTestnetBroker) -> None:
    handoff.run(tmp_path, setup, "capture")
    assert handoff.run(tmp_path, setup, "capture")["reason"] == "CAPTURE_ALREADY_EXISTS"


def test_live_writer(tmp_path: Path, setup: BinanceFuturesTestnetBroker,
                     monkeypatch: pytest.MonkeyPatch) -> None:
    handoff.run(tmp_path, setup, "capture")
    monkeypatch.setattr(handoff, "offline_blockers", lambda root, refs: ["live"])
    assert handoff.run(tmp_path, setup, "review")["reason"] == "CAPTURED_WRITER_NOT_PROVEN_ABSENT"


def test_changed_credentials(tmp_path: Path, setup: BinanceFuturesTestnetBroker) -> None:
    handoff.run(tmp_path, setup, "capture")
    other = BinanceFuturesTestnetBroker("other", "secret")
    assert handoff.run(tmp_path, other, "review")["stage"] == "BLOCKED"


def test_busy_market(tmp_path: Path, setup: BinanceFuturesTestnetBroker,
                     monkeypatch: pytest.MonkeyPatch) -> None:
    handoff.run(tmp_path, setup, "capture")

    @contextmanager
    def lease(name: str, *, directory: Path):
        yield name != "futures"

    monkeypatch.setattr(handoff, "writer_lease", lease)
    assert handoff.run(tmp_path, setup, "review")["reason"] == "MARKET_BUSY"


def test_flat_changed(tmp_path: Path, setup: BinanceFuturesTestnetBroker,
                      monkeypatch: pytest.MonkeyPatch) -> None:
    handoff.run(tmp_path, setup, "capture")
    monkeypatch.setattr(handoff, "inspect", Mock(return_value={"flat_observed": False}))
    assert handoff.run(tmp_path, setup, "review")["reason"] == "OFFLINE_OR_FLAT_CHANGED"
