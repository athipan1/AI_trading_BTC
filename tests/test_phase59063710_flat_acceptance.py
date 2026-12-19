from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading import futures_flat_acceptance as acceptance
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker


def broker_with_rows(positions: list, orders: list, algo: list) -> BinanceFuturesTestnetBroker:
    broker = BinanceFuturesTestnetBroker("fake-key", "fake-secret")
    broker._request = Mock(side_effect=[
        {"dualSidePosition": False}, positions, orders, algo,
        {"dualSidePosition": False}, positions, orders, algo,
    ])
    return broker


def test_empty_flat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = broker_with_rows([], [], [])
    monkeypatch.setattr(acceptance, "local_snapshot", lambda root: (
        [], {"halted": False, "order_attempt": None}, {}, "DRAIN",
    ))
    result = acceptance.inspect(tmp_path, broker)
    assert result["flat_observed"] is True
    assert result["demo_read_api_verified"] is True
    assert result["handoff_authorized"] is False
    assert result["single_algo_query_verified"] is False
    assert broker._request.call_count == 8
    assert all(call.args[0] == "GET" and call.kwargs["signed"] for call in broker._request.call_args_list)


@pytest.mark.parametrize("positions,orders,algo", [
    ([{"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "-0.001"}], [], []),
    ([], [{"symbol": "BTCUSDT", "orderId": 1}], []),
    ([], [], [{"symbol": "BTCUSDT", "algoId": 1}]),
])
def test_exposure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                  positions: list, orders: list, algo: list) -> None:
    monkeypatch.setattr(acceptance, "local_snapshot", lambda root: (
        [], {"halted": False, "order_attempt": None}, {}, "DRAIN",
    ))
    result = acceptance.inspect(tmp_path, broker_with_rows(positions, orders, algo))
    assert result["reason"] == "EXCHANGE_EXPOSURE_OR_ORDERS"
    assert not result["flat_observed"]


@pytest.mark.parametrize("state,mode", [
    ({"halted": True, "order_attempt": None}, "DRAIN"),
    ({"halted": False, "order_attempt": {"status": "UNKNOWN"}}, "DRAIN"),
    ({"halted": False, "order_attempt": None}, "NORMAL"),
])
def test_local_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: dict, mode: str) -> None:
    monkeypatch.setattr(acceptance, "local_snapshot", lambda root: ([], state, {}, mode))
    assert not acceptance.inspect(tmp_path, broker_with_rows([], [], []))["flat_observed"]


def test_changed_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acceptance, "local_snapshot", lambda root: (
        [], {"halted": False, "order_attempt": None}, {}, "DRAIN",
    ))
    broker = broker_with_rows([], [], [])
    broker._request.side_effect = [
        {"dualSidePosition": False}, [], [], [],
        {"dualSidePosition": False}, [], [{"symbol": "BTCUSDT", "orderId": 1}], [],
    ]
    assert acceptance.inspect(tmp_path, broker)["reason"] == "OBSERVATION_CHANGED"


def test_malformed_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(acceptance, "local_snapshot", lambda root: (
        [], {"halted": False, "order_attempt": None}, {}, "DRAIN",
    ))
    broker = broker_with_rows([], [], [])
    broker._request.side_effect = [{"dualSidePosition": False}, {"code": -1007}]
    assert not acceptance.inspect(tmp_path, broker)["demo_read_api_verified"]
