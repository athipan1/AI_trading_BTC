"""Read-only classification of historical Spot quarantine evidence.

This checks record consistency, not authenticity, account continuity or current exposure.
Never changes PositionStore, reconciliation status or accounting.
"""

from __future__ import annotations

import json
import math
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import POSITION_FILES
from app.integrations.hermes3d.runtime_operations import timestamp

STATE_LIMIT = 16 * 1024 * 1024
COMMON_CHECKS = {
    "local_unresolved", "no_recorded_exit", "no_realized_pnl",
    "entry_order_not_found", "entry_order_absent_from_history",
    "entry_fills_absent", "protective_history_absent", "open_protective_orders_absent",
}
EMA_CHECKS = {
    "triple_ema_long_triggered", "historical_entry_reconciled", "no_exit_fill_or_close",
    "symbol_order_history_empty", "symbol_trade_history_empty", "symbol_open_orders_empty",
    "no_other_unresolved_symbol_positions", "spot_strategy_states_present_and_ready",
    "matching_finalized_entry_buy",
}
COMMON_ZERO = (
    "entry_history_count", "entry_fill_count", "protective_history_count", "open_protective_order_count",
)
EMA_ZERO = ("symbol_order_count", "symbol_trade_count", "symbol_open_order_count", "other_unresolved_count")
NULL_REQUIRED = ("exit_order_id", "exit_price", "closed_at", "gross_realized_pnl", "net_realized_pnl")
NULL_OPTIONAL = (
    "exit_reason", "exit_fill_price", "exit_filled_quantity", "exit_fill_count",
    "exit_commission_by_asset", "exit_commission_quote_equivalent", "exit_slippage_bps", "realized_pnl_basis",
)


def positive(value: object) -> bool:
    return type(value) in (int, float) and 0 < value < math.inf


def zero_fields(row: dict[str, Any], keys: tuple[str, ...]) -> bool:
    return all(type(row.get(key)) is int and row[key] == 0 for key in keys)


def valid_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 32 and value.isascii() and value.isdigit()


def ema_states(evidence: dict[str, Any], order_id: str) -> bool:
    states = evidence.get("strategy_states")
    if not isinstance(states, dict) or set(states) != {"baseline", "triple_ema"}:
        return False
    for state in states.values():
        if not isinstance(state, dict) or state.get("halted") is not False or "order_attempt" not in state:
            return False
        attempt = state["order_attempt"]
        if attempt is not None and (
            not isinstance(attempt, dict) or attempt.get("status") != "FINALIZED"
        ):
            return False
    attempt = states["triple_ema"]["order_attempt"]
    return (
        isinstance(attempt, dict) and attempt.get("action") == "BUY"
        and attempt.get("order_id") == order_id and attempt.get("symbol") == "BTC/USDT"
    )


def quarantine_issues(row: dict[str, Any], *, now: datetime) -> list[str]:
    """Fixed reason codes only. A complete local audit is not a verified exchange close."""
    issues = []
    strategy = row.get("strategy_id")
    mode = row.get("exit_mode")
    baseline = strategy == "baseline" and mode == "fixed_tp_sl"
    dynamic = strategy == "triple_ema" and mode == "close_below_ema50"
    if (
        not (baseline or dynamic) or row.get("symbol") != "BTC/USDT"
        or row.get("side") != "buy" or row.get("status") != "ORPHANED"
        or not valid_id(row.get("order_id"))
        or not positive(row.get("entry_price")) or not positive(row.get("quantity"))
    ):
        issues.append("POSITION_IDENTITY_INVALID")
    if row.get("reconciliation_status") != "EXCHANGE_HISTORY_LOST":
        issues.append("RECONCILIATION_STATUS_INVALID")
    if any(key not in row or row[key] is not None for key in NULL_REQUIRED) or any(
        row.get(key) is not None for key in NULL_OPTIONAL
    ):
        issues.append("EXIT_OR_PNL_INCONSISTENT")
    reason = row.get("orphaned_reason")
    if not isinstance(reason, str) or not reason.strip() or row.get("notification_sent") is not True:
        issues.append("QUARANTINE_MARKER_INCOMPLETE")
    evidence = row.get("orphaned_evidence")
    if not isinstance(evidence, dict):
        return [*issues, "AUDIT_EVIDENCE_MISSING"]
    audited = timestamp(evidence.get("audited_at"))
    quarantined = timestamp(row.get("orphaned_at"))
    if audited is None or quarantined is None or not audited <= quarantined <= now:
        issues.append("AUDIT_TIMESTAMPS_INVALID")
    if (
        evidence.get("exchange") != "binance_spot_testnet"
        or evidence.get("symbol") != row.get("symbol")
        or evidence.get("entry_order_id") != row.get("order_id")
        or evidence.get("local_exit_mode") != mode
        or evidence.get("local_status") not in ("OPEN", "TP_HIT", "SL_HIT")
    ):
        issues.append("AUDIT_IDENTITY_MISMATCH")
    if (
        evidence.get("entry_order_lookup") != "NOT_FOUND"
        or evidence.get("entry_fills_lookup") not in ("EMPTY", "NOT_FOUND")
        or not zero_fields(evidence, COMMON_ZERO)
    ):
        issues.append("EXCHANGE_LINEAGE_INCONSISTENT")
    required = COMMON_CHECKS | (EMA_CHECKS if dynamic else {"fixed_tp_sl"})
    checks = evidence.get("checks")
    if not isinstance(checks, dict) or not required <= checks.keys() or any(
        value is not True for value in checks.values()
    ):
        issues.append("AUDIT_CHECKS_INCOMPLETE")
    if dynamic:
        if (
            evidence.get("local_status") not in ("TP_HIT", "SL_HIT")
            or evidence.get("reset_proven") is not False
            or evidence.get("operator_account_confirmation_required") is not True
            or evidence.get("operator_confirmed_discontinuity") is not True
            or not zero_fields(evidence, EMA_ZERO)
            or not isinstance(evidence.get("account_snapshot"), dict)
            or not zero_fields(evidence["account_snapshot"], ("open_orders_count",))
            or not ema_states(evidence, row.get("order_id"))
            or not all(positive(row.get(key)) for key in ("entry_fill_price", "entry_filled_quantity"))
            or type(row.get("entry_fill_count")) is not int or row["entry_fill_count"] <= 0
        ):
            issues.append("EMA_QUARANTINE_EVIDENCE_INCOMPLETE")
    return issues


def read_positions(path: Path) -> list[Any]:
    """Reject symlinks/nonregular inputs and bound the raw read before decoding."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("invalid position file")
        raw = stream.read(STATE_LIMIT + 1)
    if len(raw) > STATE_LIMIT:
        raise ValueError("oversized position store")
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("invalid position store")
    return rows


def inspect_positions(state_dir: Path, *, now: datetime | None = None) -> dict[str, Any]:
    now = now if now is not None else datetime.now(UTC)
    stores: dict[str, Any] = {}
    for index, name in enumerate(POSITION_FILES):
        result: dict[str, Any] = {
            "readable": False, "historical_quarantined": 0, "unverified_orphans": 0,
            "invalid_rows": 0, "reason_counts": {},
        }
        stores[name] = result
        try:
            rows = read_positions(state_dir / name)
            result["readable"] = True
            ids: dict[str, int] = {}
            for row in rows:
                if isinstance(row, dict) and valid_id(row.get("order_id")):
                    key = row["order_id"]
                    ids[key] = ids.get(key, 0) + 1
            for row in rows:
                if not isinstance(row, dict) or row.get("status") not in (
                    "OPEN", "TP_HIT", "SL_HIT", "CLOSED", "ORPHANED",
                ):
                    result["invalid_rows"] += 1
                    continue
                if row["status"] != "ORPHANED":
                    continue
                issues = quarantine_issues(row, now=now) if index == 0 else ["UNSUPPORTED_FUTURES_ORPHAN"]
                if valid_id(row.get("order_id")) and ids.get(row["order_id"]) != 1:
                    issues.append("DUPLICATE_ORDER_ID")
                if not issues:
                    result["historical_quarantined"] += 1
                    continue
                result["unverified_orphans"] += 1
                for issue in issues:
                    counts = result["reason_counts"]
                    counts[issue] = counts.get(issue, 0) + 1
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            result["readable"] = False
    clear = all(
        row["readable"] and row["invalid_rows"] == row["unverified_orphans"] == 0
        for row in stores.values()
    )
    return {"orphaned_clear": clear, "stores": stores, "historical_evidence_only": True}
