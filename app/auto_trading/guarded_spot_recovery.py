"""Explicit, journaled recovery of a stopped Baseline on Binance Spot Testnet.

No automatic resubmission, process termination, OCO replacement or startup.
The operator must establish the external account and offline writer boundary.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers, observe
from app.auto_trading.historical_orphan_integrity import inspect_positions, read_positions
from app.auto_trading.legacy_handoff import PROCESSES, validation_store_observation
from app.auto_trading.maintenance import HANDOFF_PENDING, ROOT, SPOT_RECOVERY_PENDING, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    config_supported,
    lifecycle_lock,
    lock_absent,
    read_private_json,
    visible_conflicts,
)
from app.auto_trading.pidfd import native_android
from app.auto_trading.state_store import AutoTradeStateStore
from app.auto_trading.writer_lease import tracked_pid_conflict, writer_lease
from app.execution import spot_protection_recovery as evidence
from app.execution.binance_testnet import BinanceTestnetBroker
from app.monitoring.binance_fill_reconciler import aggregate_binance_fills
from app.monitoring.position_store import PositionStore
from app.research.admission import LEASE, ResearchAdmission

RECORD = "spot-recovery.json"
EXIT_REASON = "RECOVERY_SL_BREACH"
CONFIRM_EXIT = "OFFLINE_TESTNET_INVENTORY_AND_EXIT_CONFIRMED"
CONFIRM_RECONCILE = "OFFLINE_TESTNET_RECONCILE_CONFIRMED"
CONFIRM_RESTORE = "OFFLINE_TESTNET_RESTORE_HALT_CONFIRMED"
STAGES = ("SUBMITTING", "ACK_OBSERVED", "COMMIT_READY", "RECONCILED", "RESTORING", "RESTORED")
SPOT_STORE = "binance-testnet-positions.json"
BASELINE = "binance-testnet-auto-baseline.json"
TRIPLE = "binance-testnet-auto-triple-ema.json"
FUTURES = "binance-futures-testnet-short-auto.json"


class Blocked(ValueError):
    """Fixed diagnostic without raw account or transport details."""


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()


def gate_dir(root: Path) -> Path:
    return root / "state" / "maintenance"


def pending(root: Path) -> bool:
    try:
        (gate_dir(root) / SPOT_RECOVERY_PENDING).lstat()
    except FileNotFoundError:
        return False
    return True


def journal(root: Path) -> dict[str, Any]:
    row = read_private_json(gate_dir(root), RECORD)
    if (
        type(row.get("schema_version")) is not int or row["schema_version"] != 1
        or row.get("stage") not in STAGES
        or row.get("client_id") != "recovery-" + evidence.identifier(row.get("entry_id"))
    ):
        raise Blocked("RECOVERY_JOURNAL_INVALID")
    evidence.identifier(row.get("list_id"))
    if evidence.amount(row.get("quantity")) <= 0 or evidence.amount(row.get("free_before")) <= 0:
        raise Blocked("RECOVERY_JOURNAL_INVALID")
    return row


def persist(root: Path, row: dict[str, Any]) -> None:
    if len(json.dumps(row, allow_nan=False).encode()) > 16384:
        raise Blocked("RECOVERY_JOURNAL_OVERSIZED")
    atomic_json(gate_dir(root), RECORD, row)


def account(broker: BinanceTestnetBroker) -> tuple[str, Decimal]:
    if broker.base_url != BinanceTestnetBroker.TESTNET_BASE_URL:
        raise Blocked("SPOT_TESTNET_ONLY")
    row = evidence.mapping(broker._request("GET", "/api/v3/account", signed=True))
    uid = evidence.identifier(row.get("uid"))
    if row.get("canTrade") is not True:
        raise Blocked("ACCOUNT_TRADE_PERMISSION_UNVERIFIED")
    btc = [item for item in evidence.rows(row.get("balances")) if item.get("asset") == "BTC"]
    if len(btc) != 1 or evidence.amount(btc[0].get("locked")) != 0:
        raise Blocked("BTC_BALANCE_LOCKED_OR_UNKNOWN")
    if evidence.rows(broker._request("GET", "/api/v3/openOrders", signed=True)):
        raise Blocked("ACCOUNT_OPEN_ORDERS_PRESENT")
    if evidence.rows(broker._request("GET", "/api/v3/openOrderList", signed=True)):
        raise Blocked("ACCOUNT_OPEN_LISTS_PRESENT")
    # Private credential/account binding; never expose the UID or raw credentials.
    key = hashlib.sha256((broker.api_key + "\0" + broker.api_secret).encode()).digest()
    binding = hmac.new(key, uid.encode(), hashlib.sha256).hexdigest()
    return binding, evidence.amount(btc[0].get("free"))


def assert_offline(root: Path) -> None:
    if not config_supported(root):
        raise Blocked("CONFIG_SCOPE_UNSUPPORTED")
    if any(tracked_pid_conflict(root, name) for name in PROCESSES) or visible_conflicts(root):
        raise Blocked("WRITERS_STILL_VISIBLE_OR_UNVERIFIED")
    validation = validation_store_observation(root)
    if validation.get("status") != "OBSERVED" or validation.get("unresolved") != 0:
        raise Blocked("VALIDATION_STORE_UNVERIFIED")
    if inspect_positions(root / "state").get("orphaned_clear") is not True:
        raise Blocked("POSITION_INTEGRITY_UNVERIFIED")


@contextmanager
def boundary(root: Path, *, recovering: bool, research_lock: Path | None) -> Iterator[BinanceTestnetBroker]:
    """No automatic stop; only a separately operator-reviewed offline boundary."""
    directory = gate_dir(root)
    trading = MaintenanceGate(directory)
    research = ResearchAdmission(root / "state" / "research-maintenance")
    with lifecycle_lock(directory), ExitStack() as stack:
        stack.enter_context(trading._lock())
        if trading._read_mode() != "DRAIN":
            raise Blocked("TRADING_DRAIN_REQUIRED")
        try:
            (directory / HANDOFF_PENDING).lstat()
        except FileNotFoundError:
            pass
        else:
            raise Blocked("OFFLINE_HANDOFF_PENDING")
        if pending(root) != recovering:
            raise Blocked("RECOVERY_PENDING_STATE_MISMATCH")
        if recovering:
            marker = read_private_json(directory, SPOT_RECOVERY_PENDING)
            if marker != {"schema_version": 1, "entry_id": journal(root)["entry_id"]}:
                raise Blocked("RECOVERY_MARKER_INVALID")
        stack.enter_context(research._lock())
        if research._read_mode() != "DRAIN" or not lock_absent(research_lock):
            raise Blocked("RESEARCH_DRAIN_OR_LEGACY_LOCK_UNVERIFIED")
        fd = research._open_private(LEASE, os.O_RDWR)
        stack.callback(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for market in ("spot", "futures"):
            acquired = stack.enter_context(writer_lease(
                market, directory=root / "state" / "trading-writers", recovery=market == "spot",
            ))
            if not acquired:
                raise Blocked("MARKET_WRITER_BUSY")
        assert_offline(root)
        spot, futures = configured_brokers()
        if spot is None or futures is None:
            raise Blocked("TESTNET_CREDENTIALS_UNVERIFIED")
        exchange = observe(None, futures)
        if any(type(exchange.get(key)) is not int or exchange[key] != 0 for key in (
            "futures_positions", "futures_open_orders", "futures_algo_orders",
        )):
            raise Blocked("FUTURES_NOT_FLAT_OR_UNVERIFIED")
        futures_rows = read_positions(root / "state" / "binance-futures-testnet-short-positions.json")
        if any(
            not isinstance(item, dict) or item.get("status") != "CLOSED"
            or item.get("reconciliation_status") not in ("RECONCILED", "PARTIAL")
            for item in futures_rows
        ):
            raise Blocked("FUTURES_LOCAL_NOT_CLEAR")
        for name in (TRIPLE, FUTURES):
            state = evidence.read_state(root / "state" / name)
            attempt = state.get("order_attempt")
            if state.get("halted") is not False or (
                attempt is not None and (
                    not isinstance(attempt, dict) or attempt.get("status") != "FINALIZED"
                )
            ):
                raise Blocked("OTHER_STRATEGY_STATE_UNVERIFIED")
        if not lock_absent(research_lock):
            raise Blocked("RESEARCH_LOCK_CHANGED")
        yield spot


def local_snapshot(root: Path, entry_id: str) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    local = read_positions(root / "state" / SPOT_STORE)
    if any(not isinstance(item, dict) for item in local):
        raise Blocked("POSITION_STORE_INVALID")
    ids = [str(item.get("order_id")) for item in local]
    if len(set(ids)) != len(ids) or ids.count(entry_id) != 1:
        raise Blocked("POSITION_IDENTITY_UNVERIFIED")
    target = next(item for item in local if str(item.get("order_id")) == entry_id)
    if any(
        item is not target and (
            item.get("status") not in ("CLOSED", "ORPHANED")
            or (item.get("status") == "CLOSED"
                and item.get("reconciliation_status") not in ("RECONCILED", "PARTIAL"))
        ) for item in local
    ):
        raise Blocked("OTHER_SPOT_POSITION_UNRESOLVED")
    state = evidence.read_state(root / "state" / BASELINE)
    return local, target, state


def assert_incident(state: dict[str, Any], entry_id: str) -> None:
    attempt = state.get("order_attempt")
    reason = state.get("halt_reason")
    if (
        state.get("halted") is not True or not isinstance(reason, str)
        or "exchange-side protection could not be established or reconciled" not in reason
        or "PROTECTION_INCOMPLETE" not in reason
        or not isinstance(attempt, dict) or attempt.get("status") != "FINALIZED"
        or attempt.get("action") != "BUY" or attempt.get("symbol") != evidence.PAIR
        or str(attempt.get("order_id")) != entry_id
    ):
        raise Blocked("BASELINE_HALT_NOT_THIS_INCIDENT")


def history_digest(history: list[dict[str, Any]]) -> str:
    return digest(sorted(history, key=lambda item: int(evidence.identifier(item.get("orderId")))))


def submit(root: Path, broker: BinanceTestnetBroker, entry_id: str, list_id: str,
           accepted_qty: Decimal, accepted_free: Decimal) -> dict[str, Any]:
    # A journal, including an old terminal one, forbids a second incident in this version.
    try:
        (gate_dir(root) / RECORD).lstat()
    except FileNotFoundError:
        pass
    else:
        raise Blocked("RECOVERY_RECORD_ALREADY_EXISTS")
    if pending(root):
        raise Blocked("RECOVERY_ALREADY_PENDING")
    local, target, state = local_snapshot(root, entry_id)
    assert_incident(state, entry_id)
    proof = evidence.inspect_expired(broker, target, list_id)
    qty = evidence.amount(proof["quantity"])
    if qty != accepted_qty or proof["price_relation"] != "SL_BREACHED_NOW":
        raise Blocked("QUANTITY_OR_CURRENT_SL_BREACH_UNVERIFIED")
    if not proof["free_balance_covers_quantity"]:
        raise Blocked("INSUFFICIENT_FREE_BTC")
    binding, free = account(broker)
    if free != accepted_free or free < qty:
        raise Blocked("REVIEWED_FREE_BALANCE_CHANGED")
    history = evidence.order_history(broker, entry_id)
    expected_ids = {entry_id, *(leg["order_id"] for leg in proof["legs"])}
    if (
        not expected_ids <= {str(item.get("orderId")) for item in history}
        or any(
            item.get("side") == "SELL" and str(item.get("orderId")) not in expected_ids
            for item in history
        )
        or any(str(item.get("clientOrderId")) == "recovery-" + entry_id for item in history)
    ):
        raise Blocked("RECOVERY_HISTORY_CONFLICT")
    row = {
        "schema_version": 1, "stage": "SUBMITTING", "entry_id": entry_id, "list_id": list_id,
        "client_id": "recovery-" + entry_id, "quantity": str(qty), "free_before": str(free),
        "binding": binding, "positions_hash": digest(local), "state_hash": digest(state),
        "history_hash": history_digest(history), "original_halt": state["halt_reason"],
        "original_halted_at": state.get("halted_at"), "created_at": datetime.now(UTC).isoformat(),
    }
    # Repeat exact evidence and boundary before intent is persisted. No retry of the POST.
    if (
        evidence.inspect_expired(broker, target, list_id)["price_relation"] != "SL_BREACHED_NOW"
        or account(broker) != (binding, free)
        or history_digest(evidence.order_history(broker, entry_id)) != row["history_hash"]
        or local_snapshot(root, entry_id) != (local, target, state)
    ):
        raise Blocked("RECOVERY_BOUNDARY_CHANGED")
    market = broker._load_market(evidence.PAIR)
    step = broker._market_step_size(market)
    bid = broker._book_price(evidence.SYMBOL, "sell")
    minimum = broker._min_notional(market)
    if (
        step <= 0 or qty % step != 0 or bid <= 0 or bid > evidence.amount(proof["stop_loss"])
        or (minimum is not None and qty * bid < minimum)
        or qty * bid > evidence.amount(broker.max_exit_notional_usdt)
    ):
        raise Blocked("EXACT_EXIT_FILTERS_UNVERIFIED")
    assert_offline(root)
    atomic_json(gate_dir(root), SPOT_RECOVERY_PENDING, {"schema_version": 1, "entry_id": entry_id})
    persist(root, row)
    # Any exception here leaves SUBMITTING. Only reconcile may query that client ID.
    result = broker.place_market_sell_quantity(evidence.PAIR, float(qty), recovery_client_id=row["client_id"])
    row["ack_order_id"] = evidence.identifier(result.get("order_id"))
    row["stage"] = "ACK_OBSERVED"
    persist(root, row)
    return row


def confirmed_exit(broker: BinanceTestnetBroker, row: dict[str, Any]) -> tuple[str, Any, Any, str]:
    binding, free = account(broker)
    qty = evidence.amount(row["quantity"])
    if not hmac.compare_digest(binding, row["binding"]) or free != evidence.amount(row["free_before"]) - qty:
        raise Blocked("ACCOUNT_OR_INVENTORY_DELTA_UNVERIFIED")
    order = evidence.mapping(broker._request(
        "GET", "/api/v3/order",
        params={"symbol": evidence.SYMBOL, "origClientOrderId": row["client_id"]}, signed=True,
    ))
    exit_id = evidence.identifier(order.get("orderId"))
    entry_id = row["entry_id"]
    if (
        order.get("symbol") != evidence.SYMBOL or order.get("clientOrderId") != row["client_id"]
        or order.get("status") != "FILLED" or order.get("side") != "SELL" or order.get("type") != "MARKET"
        or int(exit_id) <= int(entry_id) or evidence.amount(order.get("origQty")) != qty
        or evidence.amount(order.get("executedQty")) != qty
        or ("ack_order_id" in row and row["ack_order_id"] != exit_id)
    ):
        raise Blocked("RECOVERY_EXIT_NOT_EXACT_FULL_FILL")
    history = evidence.order_history(broker, entry_id)
    prior = [item for item in history if str(item.get("orderId")) != exit_id]
    if len(prior) + 1 != len(history) or history_digest(prior) != row["history_hash"]:
        raise Blocked("ORDER_HISTORY_CHANGED")
    entry = evidence.query_order(broker, entry_id)
    if entry.get("side") != "BUY" or entry.get("status") != "FILLED":
        raise Blocked("ENTRY_CHANGED")
    summaries = []
    closed_at = ""
    entry_time = 0
    for order_id, raw, is_buy in ((entry_id, entry, True), (exit_id, order, False)):
        fills = evidence.query_fills(broker, order_id)
        if (
            not fills or any(item.get("isBuyer") is not is_buy for item in fills)
            or any(evidence.amount(item.get("price")) <= 0 or evidence.amount(item.get("qty")) <= 0
                   or evidence.amount(item.get("quoteQty")) <= 0 for item in fills)
            or sum((evidence.amount(item.get("qty")) for item in fills), Decimal(0))
            != evidence.amount(raw.get("executedQty"))
            or sum((evidence.amount(item.get("quoteQty")) for item in fills), Decimal(0))
            != evidence.amount(raw.get("cummulativeQuoteQty"))
            or any(not isinstance(item.get("commissionAsset"), str) or not item["commissionAsset"]
                   or evidence.amount(item.get("commission")) < 0 for item in fills)
        ):
            raise Blocked("FILL_TOTALS_UNVERIFIED")
        summary = aggregate_binance_fills(
            fills, order_id=order_id, base_asset="BTC", quote_asset="USDT",
        )
        if not summary.commission_quote_complete:
            raise Blocked("FEE_VALUATION_UNVERIFIED")
        times = [item.get("time") for item in fills]
        if any(type(value) is not int or value <= 0 for value in times):
            raise Blocked("FILL_TIME_UNVERIFIED")
        if is_buy:
            entry_time = max(times)
            net = evidence.amount(raw.get("executedQty")) - sum((
                evidence.amount(item.get("commission")) for item in fills if item["commissionAsset"] == "BTC"
            ), Decimal(0))
            if net < qty:
                raise Blocked("ENTRY_NET_QUANTITY_CHANGED")
        else:
            if summary.commission_by_asset.get("BTC", 0) != 0 or min(times) < entry_time:
                raise Blocked("EXIT_FEE_OR_TIME_REQUIRES_REVIEW")
            closed_at = datetime.fromtimestamp(max(times) / 1000, UTC).isoformat()
        summaries.append(summary.to_dict())
    if not closed_at or account(broker) != (binding, free):
        raise Blocked("ACCOUNT_CHANGED_DURING_RECONCILIATION")
    return exit_id, summaries[0], summaries[1], closed_at


def sync_saved(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def no_temp(path: Path) -> None:
    try:
        path.with_suffix(path.suffix + ".tmp").lstat()
    except FileNotFoundError:
        return
    raise Blocked("LOCAL_TEMP_FILE_PRESENT")


def reconcile(root: Path, broker: BinanceTestnetBroker) -> dict[str, Any]:
    row = journal(root)
    if row["stage"] not in ("SUBMITTING", "ACK_OBSERVED", "COMMIT_READY", "RECONCILED"):
        raise Blocked("RECOVERY_STAGE_NOT_RECONCILABLE")
    exit_id, entry, exit_fill, closed_at = confirmed_exit(broker, row)
    local, target, state = local_snapshot(root, row["entry_id"])
    if digest(state) != row["state_hash"]:
        raise Blocked("BASELINE_STATE_CHANGED")
    path = root / "state" / SPOT_STORE
    if row["stage"] in ("SUBMITTING", "ACK_OBSERVED"):
        if digest(local) != row["positions_hash"] or target.get("status") != "OPEN":
            raise Blocked("POSITION_STATE_CHANGED")
        # Reuse the existing accounting implementation in a private scratch store.
        with tempfile.TemporaryDirectory(prefix=".recovery-", dir=gate_dir(root)) as work:
            scratch = PositionStore(Path(work) / "positions.json")
            scratch.save([target])
            scratch.mark_closed(row["entry_id"], exit_order_id=exit_id, exit_reason=EXIT_REASON,
                                exit_price=exit_fill["average_price"])
            closed = scratch.reconcile_fills(
                row["entry_id"], entry_fills=entry, exit_fills=exit_fill,
                source="binance_spot_testnet_my_trades",
            )
        if closed.get("reconciliation_status") != "RECONCILED":
            raise Blocked("ACCOUNTING_NOT_COMPLETE")
        closed.update(closed_at=closed_at, operator_recovery=True)
        replacement = [closed if item is target else item for item in local]
        row.update(stage="COMMIT_READY", exit_id=exit_id, closed_position=closed,
                   closed_positions_hash=digest(replacement))
        persist(root, row)
    if row["exit_id"] != exit_id:
        raise Blocked("RECOVERY_EXIT_ID_CHANGED")
    if row["stage"] == "COMMIT_READY":
        if digest(local) == row["positions_hash"]:
            replacement = [row["closed_position"] if item is target else item for item in local]
            if digest(replacement) != row["closed_positions_hash"]:
                raise Blocked("LOCAL_COMMIT_HASH_MISMATCH")
            assert_offline(root)
            no_temp(path)
            PositionStore(path).save(replacement)
        elif digest(local) != row["closed_positions_hash"]:
            raise Blocked("LOCAL_COMMIT_CONFLICT")
        sync_saved(path)
        row["stage"] = "RECONCILED"
        persist(root, row)
    if digest(read_positions(path)) != row["closed_positions_hash"]:
        raise Blocked("CLOSED_POSITION_COMMIT_UNVERIFIED")
    return row


def restore(root: Path, broker: BinanceTestnetBroker) -> dict[str, Any]:
    row = journal(root)
    if row["stage"] not in ("RECONCILED", "RESTORING", "RESTORED"):
        raise Blocked("RECOVERY_NOT_RECONCILED")
    exit_id, _, _, _ = confirmed_exit(broker, row)
    local, target, state = local_snapshot(root, row["entry_id"])
    if (
        exit_id != row["exit_id"] or digest(local) != row["closed_positions_hash"]
        or target.get("status") != "CLOSED" or target.get("reconciliation_status") != "RECONCILED"
    ):
        raise Blocked("CLOSED_ACCOUNTING_CHANGED")
    if row["stage"] == "RECONCILED":
        if digest(state) != row["state_hash"]:
            raise Blocked("BASELINE_STATE_CHANGED")
        assert_incident(state, row["entry_id"])
        restored = {**state, "halted": False, "halt_reason": None, "halted_at": None,
                    "last_operator_recovery": {"entry_id": row["entry_id"], "exit_id": exit_id}}
        row.update(stage="RESTORING", restored_state=restored, restored_state_hash=digest(restored))
        persist(root, row)
    path = root / "state" / BASELINE
    if row["stage"] == "RESTORING":
        if digest(state) == row["state_hash"]:
            assert_offline(root)
            no_temp(path)
            AutoTradeStateStore(path).save(row["restored_state"])
        elif digest(state) != row["restored_state_hash"]:
            raise Blocked("BASELINE_RESTORE_CONFLICT")
        sync_saved(path)
        row["stage"] = "RESTORED"
        persist(root, row)
    if digest(evidence.read_state(path)) != row["restored_state_hash"]:
        raise Blocked("BASELINE_RESTORE_UNVERIFIED")
    # Final release does not resume either gate or launch anything.
    assert_offline(root)
    (gate_dir(root) / SPOT_RECOVERY_PENDING).unlink()
    fd = os.open(gate_dir(root), os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return row


def status(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "NONE", "pending": True, "restart_authorized": False,
        "resume_authorized": False,
    }
    try:
        result["pending"] = pending(root)
        row = journal(root)
        if not result["pending"] and row["stage"] != "RESTORED":
            raise Blocked("RECOVERY_MARKER_MISSING")
        for key in ("stage", "entry_id", "list_id", "client_id", "quantity", "exit_id"):
            if key in row:
                result[key] = row[key]
    except FileNotFoundError:
        if result["pending"]:
            result["stage"] = "UNVERIFIED"
    except (OSError, ValueError, KeyError, RuntimeError, TypeError, InvalidOperation, RecursionError):
        result["stage"] = "UNVERIFIED"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "submit", "reconcile", "restore"))
    parser.add_argument("--research-lock", type=Path)
    parser.add_argument("--entry-id")
    parser.add_argument("--list-id")
    parser.add_argument("--accept-quantity", type=Decimal)
    parser.add_argument("--accept-free-btc", type=Decimal)
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    try:
        if args.command != "status":
            if not native_android():
                raise Blocked("NATIVE_TERMUX_REQUIRED")
            required = {"submit": CONFIRM_EXIT, "reconcile": CONFIRM_RECONCILE, "restore": CONFIRM_RESTORE}
            if args.confirm != required[args.command]:
                raise Blocked("EXPLICIT_OFFLINE_CONFIRMATION_REQUIRED")
            with boundary(
                ROOT, recovering=args.command != "submit", research_lock=args.research_lock,
            ) as broker:
                if args.command == "submit":
                    submit(
                        ROOT, broker, evidence.identifier(args.entry_id), evidence.identifier(args.list_id),
                        evidence.amount(args.accept_quantity), evidence.amount(args.accept_free_btc),
                    )
                elif args.command == "reconcile":
                    reconcile(ROOT, broker)
                else:
                    restore(ROOT, broker)
        print(json.dumps(status(ROOT), sort_keys=True))
        return 0
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, InvalidOperation, OverflowError) as exc:
        result = status(ROOT)
        result["status"] = "BLOCKED_REVIEW_REQUIRED"
        result["reason"] = str(exc) if isinstance(exc, (Blocked, evidence.EvidenceError)) else "UNVERIFIED"
        # Never include raw transport errors or private account binding.
        print(json.dumps(result, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
