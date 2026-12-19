from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading import futures_fence as fence
from app.auto_trading.maintenance import MaintenanceGate
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker


@pytest.fixture
def broker() -> Mock:
    result = Mock(spec=BinanceFuturesTestnetBroker)
    result.base_url = BinanceFuturesTestnetBroker.TESTNET_BASE_URL
    result.api_key = "fake"
    result.api_secret = "fake-secret"
    result._request.return_value = []
    return result


def test_account_scope(broker: Mock) -> None:
    broker._request.side_effect = [
        [{"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "1"}], [], [],
    ]
    assert fence.account_exposure(broker) == (1, 0, 0)
    assert all(call.args[0] == "GET" and "params" not in call.kwargs
               for call in broker._request.call_args_list)


def test_malformed_response(broker: Mock) -> None:
    broker._request.return_value = {"code": -2015}
    with pytest.raises(ValueError):
        fence.account_exposure(broker)


def test_wrong_host(broker: Mock) -> None:
    broker.base_url = "https://fapi.binance.com"
    with pytest.raises(ValueError):
        fence.account_exposure(broker)
    broker._request.assert_not_called()


@pytest.fixture
def capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    MaintenanceGate(tmp_path / "state" / "maintenance").enable()
    row = {"stage": "CAPTURED", "boot_id": "boot", "reference": {"pid": 123, "start": "456"},
           "binding": "fake"}
    monkeypatch.setattr(fence.handoff, "load", lambda directory, broker: row.copy())
    monkeypatch.setattr(fence.handoff, "reference", lambda root: row["reference"])
    monkeypatch.setattr(fence.handoff, "inspect", lambda root, broker: {"flat_observed": True})
    return row


def test_prepare_and_review(tmp_path: Path, broker: Mock, capture: dict) -> None:
    result = fence.run(tmp_path, broker, "prepare")
    assert result["stage"] == "INTENT_PREPARED"
    assert not result["external_fence_verified"]
    assert not result["stop_authorized"]
    assert fence.run(tmp_path, broker, "prepare")["reason"] == "INTENT_ALREADY_EXISTS"
    result = fence.run(tmp_path, broker, "review")
    assert result["stage"] == "INTENT_REVIEW_REQUIRED"
    assert not result["signal_sent"]


def test_changed_capture(tmp_path: Path, broker: Mock, capture: dict) -> None:
    assert fence.run(tmp_path, broker, "prepare")["stage"] == "INTENT_PREPARED"
    capture["binding"] = "changed"
    assert fence.run(tmp_path, broker, "review")["reason"] == "INTENT_MISMATCH"


def test_non_btc_exposure(tmp_path: Path, broker: Mock, capture: dict) -> None:
    broker._request.side_effect = [
        [{"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "1"}], [], [],
    ] * 2
    assert fence.run(tmp_path, broker, "prepare")["reason"] == "ACCOUNT_EXPOSURE_OR_UNSTABLE"
    assert not (tmp_path / "state" / "maintenance" / fence.RECORD).exists()
