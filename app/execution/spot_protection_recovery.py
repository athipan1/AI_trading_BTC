"""Read-only Spot Testnet recovery evidence. Never authorizes an exchange mutation."""

from __future__ import annotations

import argparse
import json
import os
import stat
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.historical_orphan_integrity import read_positions
from app.auto_trading.maintenance import GATE_DIR, ROOT, MaintenanceGate
from app.auto_trading.writer_lease import tracked_pid_conflict
from app.execution.binance_spot_protection import BinanceSpotProtectiveExitService
from app.execution.binance_testnet import BinanceTestnetBroker, BinanceTestnetSafetyError

SYMBOL = "BTCUSDT"
PAIR = "BTC/USDT"
LIMIT = 1000


class EvidenceError(ValueError):
    """Fixed diagnostic code, without raw exchange responses."""


def identifier(value: object) -> str:
    if type(value) not in (int, str):
        raise EvidenceError("INVALID_ORDER_ID")
    raw = str(value)
    if not raw.isascii() or not raw.isdigit() or not 1 <= len(raw) <= 20:
        raise EvidenceError("INVALID_ORDER_ID")
    if int(raw) <= 0 or str(int(raw)) != raw:
        raise EvidenceError("INVALID_ORDER_ID")
    return raw


def amount(value: object) -> Decimal:
    if type(value) not in (int, float, str, Decimal):
        raise EvidenceError("INVALID_AMOUNT")
    raw = str(value)
    if len(raw) > 64:
        raise EvidenceError("INVALID_AMOUNT")
    result = Decimal(raw)
    if not result.is_finite() or result < 0 or abs(result.adjusted()) > 30:
        raise EvidenceError("INVALID_AMOUNT")
    return result


def rows(payload: object) -> list[dict[str, Any]]:
    if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
        raise EvidenceError("INVALID_EXCHANGE_ROWS")
    return payload


def mapping(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise EvidenceError("INVALID_EXCHANGE_OBJECT")
    return payload


def order_history(
    broker: BinanceTestnetBroker, entry_id: str, *, symbol: str = SYMBOL,
) -> list[dict[str, Any]]:
    payload = rows(broker._request(
        "GET", "/api/v3/allOrders",
        params={"symbol": symbol, "orderId": int(identifier(entry_id)), "limit": LIMIT}, signed=True,
    ))
    if len(payload) >= LIMIT or any(row.get("symbol") != symbol for row in payload):
        raise EvidenceError("HISTORY_LIMIT_REACHED")
    ids = [identifier(row.get("orderId")) for row in payload]
    if len(set(ids)) != len(ids) or any(int(order_id) < int(entry_id) for order_id in ids):
        raise EvidenceError("HISTORY_SCOPE_UNVERIFIED")
    return payload


def assert_no_protection_history(broker: BinanceTestnetBroker, entry_id: str, symbol: str) -> None:
    """Manual fresh-protection path must not bypass incomplete-history reconciliation."""
    try:
        exchange_symbol, _, _ = broker._symbol_parts(symbol)
        history = order_history(broker, entry_id, symbol=exchange_symbol)
        prefix = f"protect-{entry_id}-"
        if not any(
            str(row.get("orderId")) == entry_id and row.get("symbol") == exchange_symbol
            and row.get("side") == "BUY" and row.get("status") == "FILLED" for row in history
        ):
            raise EvidenceError("ENTRY_HISTORY_MISSING")
        if any(str(row.get("clientOrderId", "")).startswith(prefix) for row in history):
            raise EvidenceError("PROTECTION_HISTORY_PRESENT")
    except (ValueError, InvalidOperation) as exc:
        raise BinanceTestnetSafetyError(
            "manual protection refused: historical protection or entry scope requires recovery review"
        ) from exc


def query_order(broker: BinanceTestnetBroker, order_id: str) -> dict[str, Any]:
    row = mapping(broker._request(
        "GET", "/api/v3/order", params={"symbol": SYMBOL, "orderId": int(order_id)}, signed=True,
    ))
    if identifier(row.get("orderId")) != order_id or row.get("symbol") != SYMBOL:
        raise EvidenceError("ORDER_IDENTITY_MISMATCH")
    return row


def query_fills(broker: BinanceTestnetBroker, order_id: str) -> list[dict[str, Any]]:
    fills = rows(broker._request(
        "GET", "/api/v3/myTrades", params={"symbol": SYMBOL, "orderId": int(order_id), "limit": LIMIT},
        signed=True,
    ))
    if len(fills) >= LIMIT or any(
        identifier(row.get("orderId")) != order_id or row.get("symbol") != SYMBOL for row in fills
    ):
        raise EvidenceError("FILL_SCOPE_UNVERIFIED")
    ids = [row.get("id") for row in fills]
    if any(type(value) is not int or value < 0 for value in ids) or len(set(ids)) != len(ids):
        raise EvidenceError("FILL_IDENTITY_UNVERIFIED")
    return fills


def inspect_expired(
    broker: BinanceTestnetBroker, position: dict[str, Any], list_id: str,
) -> dict[str, Any]:
    """Verify the exact original OCO and observed holdings without treating BTC as fungible proof."""
    entry_id, list_id = identifier(position.get("order_id")), identifier(list_id)
    if (
        position.get("symbol") != PAIR or position.get("side") != "buy"
        or position.get("strategy_id") != "baseline" or position.get("exit_mode") != "fixed_tp_sl"
        or position.get("status") != "OPEN" or position.get("reconciliation_status") != "ENTRY_RECONCILED"
        or any(position.get(field) is not None for field in (
            "exit_order_id", "exit_price", "closed_at", "net_realized_pnl", "gross_realized_pnl",
        ))
    ):
        raise EvidenceError("LOCAL_POSITION_REQUIRES_REVIEW")
    qty, sl, tp = (amount(position.get(key)) for key in ("quantity", "stop_loss", "take_profit"))
    if not qty > 0 or not 0 < sl < tp:
        raise EvidenceError("LOCAL_LEVELS_INVALID")
    service = BinanceSpotProtectiveExitService(broker)
    _, normalized_qty, normalized_tp, normalized_sl = service._normalized_levels(
        symbol=PAIR, quantity=float(qty), take_profit=float(tp), stop_loss=float(sl),
    )
    if normalized_qty != qty:
        raise EvidenceError("QUANTITY_ROUNDING_REQUIRES_REVIEW")
    entry = query_order(broker, entry_id)
    entry_fills = query_fills(broker, entry_id)
    gross = amount(entry.get("executedQty"))
    if (
        entry.get("side") != "BUY" or entry.get("status") != "FILLED" or gross <= 0
        or not entry_fills or any(row.get("isBuyer") is not True for row in entry_fills)
        or sum((amount(row.get("qty")) for row in entry_fills), Decimal(0)) != gross
    ):
        raise EvidenceError("ENTRY_FILL_UNVERIFIED")
    if any(not isinstance(row.get("commissionAsset"), str) for row in entry_fills):
        raise EvidenceError("ENTRY_COMMISSION_UNVERIFIED")
    commissions = [amount(row.get("commission")) for row in entry_fills]
    net = gross - sum(
        (fee for row, fee in zip(entry_fills, commissions, strict=True) if row["commissionAsset"] == "BTC"),
        Decimal(0),
    )
    if net < qty:
        raise EvidenceError("TRACKED_QUANTITY_EXCEEDS_NET_ENTRY")
    # Net entry may contain sub-step dust. It must round to the original tracked quantity.
    market = broker._load_market(PAIR)
    step = amount(service._filter(market, "LOT_SIZE").get("stepSize"))
    if step <= 0 or service._floor(net, step) != qty:
        raise EvidenceError("ENTRY_QUANTITY_MISMATCH")

    oco = mapping(broker._request(
        "GET", "/api/v3/orderList", params={"orderListId": int(list_id)}, signed=True,
    ))
    prefix = f"protect-{entry_id}"
    if (
        identifier(oco.get("orderListId")) != list_id or oco.get("symbol") != SYMBOL
        or oco.get("contingencyType") != "OCO" or oco.get("listClientOrderId") != prefix
        or oco.get("listStatusType") != "ALL_DONE" or oco.get("listOrderStatus") != "ALL_DONE"
    ):
        raise EvidenceError("ORIGINAL_OCO_NOT_TERMINAL_OR_MISMATCHED")
    refs = rows(oco.get("orders"))
    if (
        len(refs) != 2 or any(row.get("symbol") != SYMBOL for row in refs)
        or {row.get("clientOrderId") for row in refs} != {f"{prefix}-sl", f"{prefix}-tp"}
    ):
        raise EvidenceError("OCO_LEG_IDENTITY_UNVERIFIED")

    legs = []
    for ref in refs:
        order_id = identifier(ref.get("orderId"))
        row = query_order(broker, order_id)
        client = ref["clientOrderId"]
        is_stop = client.endswith("-sl")
        if (
            identifier(row.get("orderListId")) != list_id or row.get("clientOrderId") != client
            or row.get("side") != "SELL" or amount(row.get("origQty")) != qty
            or row.get("type") != ("STOP_LOSS" if is_stop else "LIMIT_MAKER")
            or amount(row.get("stopPrice" if is_stop else "price")) != (
                normalized_sl if is_stop else normalized_tp
            )
        ):
            raise EvidenceError("OCO_LEG_SCOPE_MISMATCH")
        fills = query_fills(broker, order_id)
        legs.append({
            "order_id": order_id, "type": row["type"], "status": row.get("status"),
            "executed_qty": str(amount(row.get("executedQty"))), "fill_count": len(fills),
            "quote_qty": str(amount(row.get("cummulativeQuoteQty"))),
        })
    if len({row["order_id"] for row in legs}) != 2 or entry_id in {row["order_id"] for row in legs}:
        raise EvidenceError("DUPLICATE_OCO_LEG")
    if any(
        row["status"] != "EXPIRED" or Decimal(row["executed_qty"]) != 0
        or Decimal(row["quote_qty"]) != 0 or row["fill_count"] != 0 for row in legs
    ):
        raise EvidenceError("OCO_NOT_EXPIRED_ZERO_FILL")

    history = order_history(broker, entry_id)
    expected = {entry_id, *(row["order_id"] for row in legs)}
    if not expected <= {identifier(row.get("orderId")) for row in history}:
        raise EvidenceError("ORDER_HISTORY_INCOMPLETE")
    for row in history:
        order_id = identifier(row.get("orderId"))
        if row.get("symbol") != SYMBOL or row.get("side") not in ("BUY", "SELL"):
            raise EvidenceError("HISTORY_SCOPE_UNVERIFIED")
        if order_id in expected:
            if order_id != entry_id and (
                row.get("status") != "EXPIRED" or amount(row.get("executedQty")) != 0
            ):
                raise EvidenceError("OCO_HISTORY_CHANGED")
            continue
        # Other activity may belong to another strategy; do not allocate holdings by guessing.
        if row.get("side") == "SELL" or str(row.get("clientOrderId", "")).startswith(prefix + "-"):
            raise EvidenceError("OTHER_EXIT_HISTORY_REQUIRES_REVIEW")

    open_orders = service.open_orders(PAIR)
    open_lists = rows(broker._request("GET", "/api/v3/openOrderList", signed=True))
    if open_orders or open_lists:
        raise EvidenceError("OPEN_ORDER_OR_LIST_PRESENT")
    account = mapping(broker._request("GET", "/api/v3/account", signed=True))
    btc = [row for row in rows(account.get("balances")) if row.get("asset") == "BTC"]
    if len(btc) != 1:
        raise EvidenceError("BTC_BALANCE_UNVERIFIED")
    free, locked = amount(btc[0].get("free")), amount(btc[0].get("locked"))
    price = amount(broker.current_price(PAIR))
    if price <= 0:
        raise EvidenceError("PRICE_UNVERIFIED")
    relation = "SL_BREACHED_NOW" if price <= normalized_sl else (
        "TP_BREACHED_NOW" if price >= normalized_tp else "BETWEEN_LEVELS_NOW"
    )
    return {
        "evidence_state": "EXPIRED_ZERO_FILL_OBSERVED",
        "entry_order_id": entry_id, "order_list_id": list_id, "legs": legs,
        "quantity": str(qty), "price": str(price), "stop_loss": str(normalized_sl),
        "take_profit": str(normalized_tp), "price_relation": relation,
        "free_balance_covers_quantity": free >= qty, "locked_btc": str(locked),
        "entry_net_quantity": str(net),
        "historical_level_breach_verified": False, "inventory_ownership_verified": False,
    }


def read_state(path: Path) -> dict[str, Any]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise EvidenceError("BASELINE_STATE_INVALID")
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise EvidenceError("BASELINE_STATE_INVALID")
    return mapping(json.loads(raw))


def inspect_recovery(broker: BinanceTestnetBroker, entry_id: str, list_id: str) -> dict[str, Any]:
    """Read local state with before/after checks; absence of a race is not writer proof."""
    report: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(), "status": "BLOCKED",
        "order_sent": False, "state_mutated": False, "rearm_authorized": False,
        "halt_reset_authorized": False, "restart_authorized": False,
        "blockers": ["LEGACY_WRITER_AND_ACCOUNT_BOUNDARY_UNVERIFIED", "OPERATOR_RECOVERY_REVIEW_REQUIRED"],
    }
    try:
        positions_path = ROOT / "state/binance-testnet-positions.json"
        state_path = ROOT / "state/binance-testnet-auto-baseline.json"
        if not state_path.is_file():
            raise EvidenceError("BASELINE_STATE_MISSING")
        local = read_positions(positions_path)
        before = read_state(state_path)
        if any(not isinstance(row, dict) for row in local):
            raise EvidenceError("LOCAL_POSITION_STORE_INVALID")
        matches = [row for row in local if str(row.get("order_id")) == entry_id]
        if len(matches) != 1:
            raise EvidenceError("LOCAL_ENTRY_NOT_UNIQUE")
        other = [
            row for row in local if row.get("status") in ("OPEN", "TP_HIT", "SL_HIT")
            and str(row.get("order_id")) != entry_id
        ]
        report["other_unresolved_positions"] = len(other)
        report["baseline_halted"] = before.get("halted") is True
        attempt = before.get("order_attempt")
        report["baseline_attempt_finalized"] = (
            isinstance(attempt, dict) and attempt.get("status") == "FINALIZED"
            and attempt.get("action") == "BUY" and str(attempt.get("order_id")) == entry_id
            and attempt.get("symbol") == PAIR
        )
        if not report["baseline_halted"] or not report["baseline_attempt_finalized"]:
            raise EvidenceError("BASELINE_HALT_OR_ATTEMPT_UNVERIFIED")
        report["maintenance_mode"] = MaintenanceGate(GATE_DIR).status()
        report["tracked_spot_auto_conflict"] = tracked_pid_conflict(ROOT, "spot-auto")
        report.update(inspect_expired(broker, matches[0], list_id))
        if read_positions(positions_path) != local or read_state(state_path) != before:
            raise EvidenceError("LOCAL_STATE_CHANGED")
        if report["maintenance_mode"] != "DRAIN":
            report["blockers"].append("TRADING_DRAIN_UNVERIFIED")
        if report["tracked_spot_auto_conflict"]:
            report["blockers"].append("TRACKED_SPOT_AUTO_LIVE_OR_UNVERIFIED")
        if other:
            report["blockers"].append("OTHER_UNRESOLVED_POSITIONS")
        if not report["free_balance_covers_quantity"] or Decimal(report["locked_btc"]) != 0:
            report["blockers"].append("BALANCE_REVIEW_REQUIRED")
        if report["price_relation"] != "BETWEEN_LEVELS_NOW":
            report["blockers"].append("ORIGINAL_LEVEL_BREACHED_NOW")
        else:
            report["blockers"].append("HISTORICAL_LEVEL_BREACH_UNVERIFIED")
        report["status"] = "EVIDENCE_OBSERVED_REVIEW_REQUIRED"
    except EvidenceError as exc:
        report["blockers"].append(str(exc))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, InvalidOperation, OverflowError):
        report["blockers"].append("EVIDENCE_UNVERIFIED")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--order-id", required=True)
    parser.add_argument("--order-list-id", required=True)
    args = parser.parse_args()
    try:
        entry_id, list_id = identifier(args.order_id), identifier(args.order_list_id)
        broker = BinanceTestnetBroker(
            os.environ.get("BINANCE_TESTNET_API_KEY", ""),
            os.environ.get("BINANCE_TESTNET_API_SECRET", ""),
        )
        result = inspect_recovery(broker, entry_id, list_id)
    except (OSError, ValueError, RuntimeError):
        result = {
            "status": "BLOCKED", "blockers": ["CONFIGURATION_OR_ID_UNVERIFIED"],
            "order_sent": False, "state_mutated": False, "rearm_authorized": False,
            "halt_reset_authorized": False, "restart_authorized": False,
        }
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "EVIDENCE_OBSERVED_REVIEW_REQUIRED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
