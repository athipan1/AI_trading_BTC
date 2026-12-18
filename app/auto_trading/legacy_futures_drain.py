"""Read-only Futures drain evidence. Never sends orders or signals."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import amount, configured_brokers, count_orders, rows
from app.auto_trading.historical_orphan_integrity import read_positions
from app.auto_trading.legacy_handoff import process_evidence
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.runtime_adoption import adoption_status
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.spot_protection_recovery import read_state


def exchange_snapshot(broker: BinanceFuturesTestnetBroker) -> tuple[Decimal, int, int]:
    if broker.base_url != BinanceFuturesTestnetBroker.TESTNET_BASE_URL:
        raise ValueError("demo only")
    params = {"symbol": "BTCUSDT"}
    positions = rows(broker._request("GET", "/fapi/v3/positionRisk", params=params, signed=True))
    sides = [row.get("positionSide") for row in positions]
    if not positions or len(set(sides)) != len(sides) or any(
        row.get("symbol") != "BTCUSDT" or row.get("positionSide") not in ("BOTH", "LONG", "SHORT")
        for row in positions
    ):
        raise ValueError("position identity")
    if any(row.get("positionSide") == "LONG" and amount(row.get("positionAmt")) != 0 for row in positions):
        raise ValueError("unsupported long exposure")
    active = [amount(row.get("positionAmt")) for row in positions if amount(row.get("positionAmt")) != 0]
    if len(active) > 1 or any(qty > 0 for qty in active):
        raise ValueError("unsupported exposure")
    orders = count_orders(
        broker._request("GET", "/fapi/v1/openOrders", params=params, signed=True), "orderId",
    )
    algo = count_orders(
        broker._request("GET", "/fapi/v1/openAlgoOrders", params=params, signed=True), "algoId",
    )
    return (abs(active[0]) if active else Decimal(0), orders, algo)


def classify(
    positions: list[dict[str, Any]], state: dict[str, Any], snapshot: tuple[Decimal, int, int],
) -> dict[str, Any]:
    qty, orders, algo = snapshot
    result: dict[str, Any] = {
        "exchange_short_quantity": str(qty), "open_orders": orders, "algo_orders": algo,
        "protection": "UNVERIFIED", "stage": "BLOCKED",
    }
    attempt = state.get("order_attempt")
    if state.get("halted") is not False or "order_attempt" not in state or (
        attempt is not None and (not isinstance(attempt, dict) or attempt.get("status") != "FINALIZED")
    ):
        return {**result, "reason": "ATTEMPT_OR_HALT_UNVERIFIED"}
    active = [row for row in positions if row.get("status") != "CLOSED"]
    if orders or algo:
        return {**result, "reason": "EXCHANGE_ORDERS_REQUIRE_REVIEW"}
    if not qty and not active:
        if any(row.get("reconciliation_status") != "RECONCILED" for row in positions):
            return {**result, "reason": "CLOSED_FILL_RECONCILIATION_REQUIRED"}
        return {**result, "stage": "FLAT_OBSERVED", "reason": "OFFLINE_BOUNDARY_STILL_REQUIRED"}
    if len(active) != 1 or not qty:
        return {**result, "reason": "LOCAL_EXCHANGE_MISMATCH"}
    row = active[0]
    if (
        row.get("status") != "OPEN" or row.get("symbol") != "BTC/USDT"
        or row.get("strategy_id") != "triple_ema_short" or row.get("side") != "sell"
        or Decimal(str(row.get("quantity"))) != qty
    ):
        return {**result, "reason": "LOCAL_EXCHANGE_MISMATCH"}
    stop, target = (Decimal(str(row.get(key))) for key in ("stop_loss", "take_profit"))
    if not stop.is_finite() or not target.is_finite() or not stop > target > 0:
        return {**result, "reason": "INVALID_SOFTWARE_LEVELS"}
    return {
        **result, "stage": "ACTIVE_SHORT_OBSERVED", "protection": "SOFTWARE_LEVELS_ONLY",
        "stop_loss": str(stop), "take_profit": str(target), "reason": "KEEP_EXIT_MONITOR_RUNNING",
    }


def report(root: Path, broker: BinanceFuturesTestnetBroker | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED", "stop_authorized": False,
        "restart_authorized": False, "entry_suppression_verified": False,
    }
    try:
        if broker is None:
            return result
        path = root / "state"
        position_path = path / "binance-futures-testnet-short-positions.json"
        state_path = path / "binance-futures-testnet-short-auto.json"
        process = process_evidence(root, Path("/proc"), "futures-short")
        local = read_positions(position_path)
        state = read_state(state_path)
        first = exchange_snapshot(broker)
        observed = classify(local, state, first)
        if (
            exchange_snapshot(broker) != first or read_positions(position_path) != local
            or read_state(state_path) != state
            or process_evidence(root, Path("/proc"), "futures-short") != process
        ):
            return {**result, "reason": "OBSERVATION_CHANGED"}
        adoption = adoption_status(root, path / "maintenance", Path("/proc"), "futures-short",
                                   now=datetime.now(UTC))
        return {
            **result, **observed, "process": process,
            "tracked_gate_adoption": adoption,
            "entry_fence_scope": "TRACKED_ENGINE_ONLY" if adoption == "DRAIN_OBSERVED" else "UNVERIFIED",
            "requested_mode": MaintenanceGate(path / "maintenance").status(),
        }
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, InvalidOperation, RecursionError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect",))
    parser.parse_args()
    _, broker = configured_brokers()
    print(json.dumps(report(ROOT, broker), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
