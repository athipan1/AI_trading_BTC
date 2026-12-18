from decimal import Decimal
from unittest.mock import Mock

import pytest

from app.auto_trading.futures_protective_cutover import inspect, protection_plan
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker


def test_candidate_is_close_only_and_rounds_inward() -> None:
    plan = protection_plan(*map(Decimal, ("0.0012", "45067.84", "43958.62", "44500", "0.1")))
    assert [p["triggerPrice"] for p in plan] == ["45067.8", "43958.7"]
    assert [p["type"] for p in plan] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
    for p in plan:
        assert p["side"] == "BUY"
        assert p["closePosition"] == "true"
        assert p["positionSide"] == "BOTH"
        assert "quantity" not in p


@pytest.mark.parametrize("price", ["45067.84", "43958.62", "45067.81", "NaN", "0"])
def test_invalid_or_crossed_levels(price: str) -> None:
    with pytest.raises(ValueError):
        protection_plan(*map(Decimal, ("0.0012", "45067.84", "43958.62", price, "0.1")))


def test_missing_broker_never_authorizes() -> None:
    result = inspect(None)
    assert result["stage"] == "BLOCKED"
    assert not result["submit_authorized"]
    assert not result["restart_authorized"]


def test_review_only(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = Mock(spec=BinanceFuturesTestnetBroker)
    broker.base_url = BinanceFuturesTestnetBroker.TESTNET_BASE_URL
    broker._request.return_value = {"dualSidePosition": False}
    broker._market.return_value = {"filters": [
        {"filterType": "PRICE_FILTER", "tickSize": "0.1", "minPrice": "0.1", "maxPrice": "1000000"},
    ]}
    broker.current_price.return_value = 44500
    evidence = {
        "stage": "ACTIVE_SHORT_OBSERVED", "requested_mode": "DRAIN",
        "exchange_short_quantity": "0.0012", "stop_loss": "45067.84", "take_profit": "43958.62",
    }
    monkeypatch.setattr("app.auto_trading.futures_protective_cutover.report", Mock(return_value=evidence))
    result = inspect(broker)
    assert result["stage"] == "PLAN_REVIEW_REQUIRED"
    assert not result["submit_authorized"]
    assert not result["stop_authorized"]
    assert not result["exchange_protection_verified"]
    assert not result["order_sent"]
    broker._request.assert_called_once_with("GET", "/fapi/v1/positionSide/dual", signed=True)
