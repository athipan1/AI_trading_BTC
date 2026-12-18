from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading.protective_exit_journal import Journal
from app.auto_trading.simulated_protective_exchange import prepare
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import (
    PATH,
    classify_error,
    credential_binding,
    query,
    request_payload,
    validate_response,
)


def fixture(tmp_path: Path):
    broker = BinanceFuturesTestnetBroker("fake-key", "fake-secret")
    intent = prepare(
        Journal(tmp_path / "journal"), (credential_binding(broker), "entry", 1),
        Decimal("1"), Decimal("110"), Decimal("90"), Decimal("100"), Decimal("1"),
    )
    payload = request_payload(intent, "sl")
    row = {**payload, "orderType": payload["type"], "closePosition": True, "algoId": 123, "algoStatus": "NEW"}
    return broker, intent, payload, row


def test_query_only(tmp_path: Path) -> None:
    broker, intent, payload, row = fixture(tmp_path)
    broker._request = Mock(return_value=row)
    result = query(broker, intent, "sl")
    broker._request.assert_called_once_with(
        "GET", PATH, params={"clientAlgoId": payload["clientAlgoId"]}, signed=True,
    )
    assert result["algo_id"] == "123"
    assert not result["submit_authorized"]
    assert "quantity" not in payload and "reduceOnly" not in payload


@pytest.mark.parametrize("key,value", [
    ("clientAlgoId", "wrong"), ("orderType", "MARKET"), ("closePosition", "true"),
    ("triggerPrice", "111"), ("algoId", True), ("algoStatus", "UNKNOWN"), ("symbol", "ETHUSDT"),
])
def test_response_mismatch(tmp_path: Path, key: str, value: object) -> None:
    _, _, payload, row = fixture(tmp_path)
    with pytest.raises(ValueError):
        validate_response(payload, {**row, key: value})


def test_binding_mismatch(tmp_path: Path) -> None:
    _, intent, _, _ = fixture(tmp_path)
    broker = BinanceFuturesTestnetBroker("other-key", "other-secret")
    broker._request = Mock()
    with pytest.raises(ValueError):
        query(broker, intent, "sl")
    broker._request.assert_not_called()


def test_timeout(tmp_path: Path) -> None:
    broker, intent, _, _ = fixture(tmp_path)
    broker._request = Mock(side_effect=RuntimeError("timeout"))
    assert query(broker, intent, "sl")["stage"] == "QUERY_UNCONFIRMED"
    assert broker._request.call_count == 1


@pytest.mark.parametrize("code,stage", [
    (-2013, "NOT_FOUND_UNCONFIRMED"), (-1007, "AMBIGUOUS"),
    (-4116, "DUPLICATE_UNCONFIRMED"), (None, "UNKNOWN"),
])
def test_error_classification(code: object, stage: str) -> None:
    assert classify_error(code) == stage


def test_finished_not_fill_proof(tmp_path: Path) -> None:
    _, _, payload, row = fixture(tmp_path)
    assert not validate_response(payload, {**row, "algoStatus": "FINISHED"})["fills_verified"]
