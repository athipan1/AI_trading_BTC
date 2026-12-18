"""Read-only protective exit planning; never authorizes cutover or submits orders."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from typing import Any

from app.auto_trading.exchange_readiness import amount, configured_brokers, rows
from app.auto_trading.legacy_futures_drain import report
from app.auto_trading.maintenance import ROOT
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker


def protection_plan(
    quantity: Decimal, stop: Decimal, target: Decimal, price: Decimal, tick: Decimal,
) -> list[dict[str, str]]:
    if not all(x.is_finite() and x > 0 for x in (quantity, stop, target, price, tick)):
        raise ValueError("invalid levels")
    if not target < price < stop:
        raise ValueError("original level breached")
    # Round inward, never widen the original loss boundary.
    sl = stop // tick * tick
    tp = -(-target // tick) * tick
    if tp < target:
        tp += tick
    if not target <= tp < price < sl <= stop:
        raise ValueError("tick normalization crosses current price")
    return [
        {
            "symbol": "BTCUSDT", "side": "BUY", "positionSide": "BOTH",
            "algoType": "CONDITIONAL", "type": kind, "triggerPrice": format(level, "f"),
            "workingType": "CONTRACT_PRICE", "closePosition": "true",
        }
        for kind, level in (("STOP_MARKET", sl), ("TAKE_PROFIT_MARKET", tp))
    ]


def inspect(broker: BinanceFuturesTestnetBroker | None) -> dict[str, Any]:
    blocked: dict[str, Any] = {
        "stage": "BLOCKED", "submit_authorized": False, "stop_authorized": False,
        "restart_authorized": False, "order_sent": False,
        "reason": "EVIDENCE_UNVERIFIED",
    }
    try:
        if broker is None or broker.base_url != BinanceFuturesTestnetBroker.TESTNET_BASE_URL:
            return blocked
        first = report(ROOT, broker)
        if first.get("stage") != "ACTIVE_SHORT_OBSERVED" or first.get("requested_mode") != "DRAIN":
            return {**blocked, "reason": "ACTIVE_DRAIN_EVIDENCE_REQUIRED"}
        mode = broker._request("GET", "/fapi/v1/positionSide/dual", signed=True)
        if not isinstance(mode, dict) or mode.get("dualSidePosition") is not False:
            return {**blocked, "reason": "ONE_WAY_MODE_REQUIRED"}
        market = broker._market("BTC/USDT")
        filters = [x for x in rows(market.get("filters")) if x.get("filterType") == "PRICE_FILTER"]
        if len(filters) != 1:
            return blocked
        tick = amount(filters[0].get("tickSize"))
        price = Decimal(str(broker.current_price("BTC/USDT")))
        plan = protection_plan(
            Decimal(first["exchange_short_quantity"]), Decimal(first["stop_loss"]),
            Decimal(first["take_profit"]), price, tick,
        )
        low, high = (amount(filters[0].get(k)) for k in ("minPrice", "maxPrice"))
        if not 0 < low <= high or any(not low <= Decimal(p["triggerPrice"]) <= high for p in plan):
            return blocked
        if report(ROOT, broker) != first:
            return {**blocked, "reason": "OBSERVATION_CHANGED"}
        return {
            **blocked, "stage": "PLAN_REVIEW_REQUIRED", "candidate_orders": plan,
            "observed_quantity": first["exchange_short_quantity"], "observed_price": str(price),
            "reason": "LEGACY_EXIT_CONFLICT_AND_ACCOUNT_BOUNDARY_UNVERIFIED",
            "exchange_protection_verified": False,
        }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, InvalidOperation, RecursionError):
        return blocked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect",))
    parser.parse_args()
    _, broker = configured_brokers()
    print(json.dumps(inspect(broker), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
