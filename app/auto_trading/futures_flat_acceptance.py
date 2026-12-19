"""Operator-run demo GET acceptance; observations never authorize handoff."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from decimal import InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers, count_orders, futures_positions
from app.auto_trading.historical_orphan_integrity import read_positions
from app.auto_trading.legacy_futures_drain import classify
from app.auto_trading.legacy_handoff import process_evidence
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding
from app.execution.spot_protection_recovery import read_state


def snapshot(broker: BinanceFuturesTestnetBroker) -> tuple[int, int, int]:
    if broker.base_url != BinanceFuturesTestnetBroker.TESTNET_BASE_URL:
        raise ValueError("demo only")
    mode = broker._request("GET", "/fapi/v1/positionSide/dual", signed=True)
    if not isinstance(mode, dict) or mode.get("dualSidePosition") is not False:
        raise ValueError("one-way mode required")
    params = {"symbol": "BTCUSDT"}
    positions = futures_positions(broker._request(
        "GET", "/fapi/v3/positionRisk", params=params, signed=True,
    ))
    orders = count_orders(broker._request(
        "GET", "/fapi/v1/openOrders", params=params, signed=True,
    ), "orderId")
    algo = count_orders(broker._request(
        "GET", "/fapi/v1/openAlgoOrders", params=params, signed=True,
    ), "algoId")
    return positions, orders, algo


def local_snapshot(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any], str]:
    state = root / "state"
    return (
        read_positions(state / "binance-futures-testnet-short-positions.json"),
        read_state(state / "binance-futures-testnet-short-auto.json"),
        process_evidence(root, Path("/proc"), "futures-short"),
        MaintenanceGate(state / "maintenance").status(),
    )


def inspect(root: Path, broker: BinanceFuturesTestnetBroker | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "demo_read_api_verified": False, "flat_observed": False,
        "account_identity_verified": False, "exclusive_ownership_verified": False,
        "entry_suppression_verified": False, "single_algo_query_verified": False,
        "submit_authorized": False, "stop_authorized": False, "restart_authorized": False,
        "handoff_authorized": False, "order_sent": False,
    }
    try:
        if broker is None:
            return result
        binding = credential_binding(broker)
        before = local_snapshot(root)
        first = snapshot(broker)
        second = snapshot(broker)
        after = local_snapshot(root)
        if binding != credential_binding(broker) or before != after or first != second:
            return {**result, "reason": "OBSERVATION_CHANGED"}
        result.update(
            demo_read_api_verified=True, futures_positions=first[0],
            futures_open_orders=first[1], futures_algo_orders=first[2],
            requested_mode=after[3],
        )
        if any(first):
            return {**result, "reason": "EXCHANGE_EXPOSURE_OR_ORDERS"}
        if after[3] != "DRAIN":
            return {**result, "reason": "DRAIN_NOT_CONFIRMED"}
        # Reuse existing local attempt and closed-fill reconciliation checks.
        from decimal import Decimal

        local = classify(after[0], after[1], (Decimal(0), 0, 0))
        if local["stage"] != "FLAT_OBSERVED":
            return {**result, "reason": local["reason"]}
        return {
            **result, "stage": "FLAT_OBSERVED_REVIEW_REQUIRED", "flat_observed": True,
            "reason": "EXCLUSIVE_OWNERSHIP_AND_OFFLINE_BOUNDARY_REQUIRED",
        }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, InvalidOperation, RecursionError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect",))
    parser.parse_args()
    started = datetime.now(UTC)
    _, broker = configured_brokers()
    result = inspect(ROOT, broker)
    result.update(started_at=started.isoformat(), checked_at=datetime.now(UTC).isoformat())
    print(json.dumps(result, sort_keys=True))
    return 1  # No handoff authorization, even on a successful observation.


if __name__ == "__main__":
    raise SystemExit(main())
