from __future__ import annotations

from datetime import UTC, datetime
from math import isfinite
from typing import Any

from app.auto_trading.state_store import AutoTradeStateStore
from app.execution.binance_testnet import BinanceTestnetBroker
from app.monitoring.position_store import PositionStore


class SpotOrphanAuditService:
    """Read-only proof that an unresolved local Spot position lost exchange lineage."""

    ENTRY_NOT_FOUND_CODE = "code=-2013"
    UNRESOLVED_STATUSES = {"OPEN", "TP_HIT", "SL_HIT"}

    def __init__(
        self,
        *,
        broker: BinanceTestnetBroker,
        position_store: PositionStore,
        state_stores: dict[str, AutoTradeStateStore] | None = None,
    ) -> None:
        self.broker = broker
        self.position_store = position_store
        self.state_stores = state_stores or {}

    @staticmethod
    def _client_prefix(order_id: str) -> str:
        return f"protect-{str(order_id)[-20:]}-"

    @classmethod
    def _is_not_found(cls, exc: Exception) -> bool:
        return cls.ENTRY_NOT_FOUND_CODE in str(exc)

    def _entry_order_lookup(
        self,
        *,
        exchange_symbol: str,
        order_id: str,
    ) -> tuple[str, dict[str, Any] | None]:
        try:
            payload = self.broker._request(
                "GET",
                "/api/v3/order",
                params={"symbol": exchange_symbol, "orderId": int(order_id)},
                signed=True,
            )
        except RuntimeError as exc:
            if self._is_not_found(exc):
                return "NOT_FOUND", None
            raise
        if not isinstance(payload, dict):
            raise RuntimeError("Binance Spot Testnet returned invalid order lookup payload")
        return "FOUND", payload

    def _entry_fills(
        self,
        *,
        exchange_symbol: str,
        order_id: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        try:
            payload = self.broker._request(
                "GET",
                "/api/v3/myTrades",
                params={"symbol": exchange_symbol, "orderId": int(order_id)},
                signed=True,
            )
        except RuntimeError as exc:
            if self._is_not_found(exc):
                return "NOT_FOUND", []
            raise
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise RuntimeError("Binance Spot Testnet returned invalid myTrades payload")
        if any(str(row.get("orderId")) != str(order_id) for row in payload):
            raise RuntimeError("Binance Spot Testnet returned unexpected order fills")
        fills = [
            item
            for item in payload
            if isinstance(item, dict) and str(item.get("orderId")) == str(order_id)
        ]
        return "FOUND" if fills else "EMPTY", fills

    @staticmethod
    def _positive_number(value: object) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and isfinite(value)
            and value > 0
        )

    def _state_checks(self, position: dict[str, Any]) -> tuple[dict[str, bool], dict[str, Any]]:
        states: dict[str, Any] = {}
        for name in ("baseline", "triple_ema"):
            store = self.state_stores.get(name)
            if store is not None and store.path.is_file():
                states[name] = store.load()
        triple = states.get("triple_ema", {})
        attempt = triple.get("order_attempt")
        matching_buy = (
            isinstance(attempt, dict)
            and attempt.get("status") == "FINALIZED"
            and attempt.get("action") == "BUY"
            and str(attempt.get("order_id")) == str(position["order_id"])
            and attempt.get("symbol") == position.get("symbol")
            and attempt.get("error") is None
        )
        states_safe = len(states) == 2 and all(
            state.get("halted") is False
            and (
                state.get("order_attempt") is None
                or (
                    isinstance(state["order_attempt"], dict)
                    and state["order_attempt"].get("status") == "FINALIZED"
                    and state["order_attempt"].get("error") is None
                )
            )
            for state in states.values()
        )
        checks = {
            "spot_strategy_states_present_and_ready": states_safe,
            "matching_finalized_entry_buy": matching_buy,
        }
        evidence = {
            name: {
                "halted": state.get("halted"),
                "order_attempt": {
                    key: (state.get("order_attempt") or {}).get(key)
                    for key in ("status", "action", "order_id", "symbol")
                } if isinstance(state.get("order_attempt"), dict) else None,
            }
            for name, state in states.items()
        }
        return checks, evidence

    def audit(self, *, order_id: str) -> dict[str, Any]:
        matches = [
            item
            for item in self.position_store.load()
            if str(item.get("order_id")) == str(order_id)
        ]
        if len(matches) != 1:
            raise RuntimeError("expected exactly one local position for orphan audit")
        position = matches[0]
        symbol = str(position.get("symbol") or "")
        if not symbol:
            raise RuntimeError("local position is missing symbol")

        exchange_symbol, _, _ = self.broker._symbol_parts(symbol)
        entry_lookup, entry_order = self._entry_order_lookup(
            exchange_symbol=exchange_symbol,
            order_id=str(order_id),
        )
        fills_lookup, entry_fills = self._entry_fills(
            exchange_symbol=exchange_symbol,
            order_id=str(order_id),
        )

        all_orders = self.broker._request(
            "GET",
            "/api/v3/allOrders",
            params={"symbol": exchange_symbol, "limit": 1000},
            signed=True,
        )
        if not isinstance(all_orders, list) or any(not isinstance(row, dict) for row in all_orders):
            raise RuntimeError("Binance Spot Testnet returned invalid allOrders payload")

        open_orders = self.broker._request(
            "GET",
            "/api/v3/openOrders",
            params={"symbol": exchange_symbol},
            signed=True,
        )
        if not isinstance(open_orders, list) or any(not isinstance(row, dict) for row in open_orders):
            raise RuntimeError("Binance Spot Testnet returned invalid openOrders payload")

        prefix = self._client_prefix(str(order_id))
        entry_history = [
            item
            for item in all_orders
            if isinstance(item, dict) and str(item.get("orderId")) == str(order_id)
        ]
        protective_history = [
            item
            for item in all_orders
            if isinstance(item, dict)
            and str(item.get("clientOrderId", "")).startswith(prefix)
        ]
        open_protective = [
            item
            for item in open_orders
            if isinstance(item, dict)
            and str(item.get("clientOrderId", "")).startswith(prefix)
        ]

        account = self.broker.account_snapshot(symbol)
        local_status = str(position.get("status", "")).upper()
        local_exit_mode = str(position.get("exit_mode", "")).lower()
        has_recorded_exit = (
            position.get("exit_order_id") is not None
            or position.get("exit_price") is not None
        )
        has_realized_pnl = (
            position.get("gross_realized_pnl") is not None
            or position.get("net_realized_pnl") is not None
        )

        checks = {
            "local_unresolved": local_status in self.UNRESOLVED_STATUSES,
            "fixed_tp_sl": local_exit_mode == "fixed_tp_sl",
            "no_recorded_exit": not has_recorded_exit,
            "no_realized_pnl": not has_realized_pnl,
            "entry_order_not_found": entry_lookup == "NOT_FOUND" and entry_order is None,
            "entry_order_absent_from_history": len(entry_history) == 0,
            "entry_fills_absent": len(entry_fills) == 0,
            "protective_history_absent": len(protective_history) == 0,
            "open_protective_orders_absent": len(open_protective) == 0,
        }
        dynamic = local_exit_mode == "close_below_ema50"
        dynamic_evidence: dict[str, Any] = {}
        if dynamic:
            # EMA software exits have no deterministic OCO order lineage. Require
            # an empty current symbol history, not just missing protective orders.
            checks.pop("fixed_tp_sl")
            trades = self.broker._request(
                "GET", "/api/v3/myTrades",
                params={"symbol": exchange_symbol, "limit": 1000}, signed=True,
            )
            if not isinstance(trades, list) or any(not isinstance(row, dict) for row in trades):
                raise RuntimeError("Binance Spot Testnet returned invalid symbol trades payload")
            state_checks, state_evidence = self._state_checks(position)
            other_unresolved = [
                row for row in self.position_store.unresolved_positions(symbol)
                if str(row.get("order_id")) != str(order_id)
            ]
            checks.update({
                "triple_ema_long_triggered": (
                    position.get("strategy_id") == "triple_ema"
                    and position.get("side") == "buy"
                    and local_status in {"SL_HIT", "TP_HIT"}
                    and symbol == "BTC/USDT"
                ),
                "historical_entry_reconciled": (
                    position.get("reconciliation_status") == "ENTRY_RECONCILED"
                    and self._positive_number(position.get("entry_fill_count"))
                    and self._positive_number(position.get("entry_filled_quantity"))
                    and self._positive_number(position.get("entry_fill_price"))
                ),
                "no_exit_fill_or_close": all(
                    position.get(key) is None for key in (
                        "exit_fill_price", "exit_filled_quantity", "exit_fill_count",
                        "closed_at", "exit_reason",
                    )
                ),
                "symbol_order_history_empty": len(all_orders) == 0,
                "symbol_trade_history_empty": len(trades) == 0,
                "symbol_open_orders_empty": (
                    len(open_orders) == 0 and account.get("open_orders_count") == 0
                ),
                "no_other_unresolved_symbol_positions": not other_unresolved,
                **state_checks,
            })
            dynamic_evidence = {
                "symbol_order_count": len(all_orders),
                "symbol_trade_count": len(trades),
                "symbol_open_order_count": len(open_orders),
                "other_unresolved_count": len(other_unresolved),
                "strategy_states": state_evidence,
                "reset_proven": False,
                "operator_account_confirmation_required": True,
            }
        eligible = all(checks.values())

        evidence = {
            "audited_at": datetime.now(UTC).isoformat(),
            "exchange": "binance_spot_testnet",
            "symbol": symbol,
            "entry_order_id": str(order_id),
            "entry_order_lookup": entry_lookup,
            "entry_fills_lookup": fills_lookup,
            "entry_history_count": len(entry_history),
            "entry_fill_count": len(entry_fills),
            "protective_history_count": len(protective_history),
            "open_protective_order_count": len(open_protective),
            "account_snapshot": {
                "base_total": account.get("base_total"),
                "quote_total": account.get("quote_total"),
                "reference_price": account.get("reference_price"),
                "open_orders_count": account.get("open_orders_count"),
            },
            "local_status": local_status,
            "local_exit_mode": local_exit_mode,
            "checks": checks,
            **dynamic_evidence,
        }
        return {
            "order_id": str(order_id),
            "eligible_for_quarantine": eligible,
            "checks": checks,
            "evidence": evidence,
        }

    def quarantine(
        self,
        *,
        order_id: str,
        reason: str,
        audit: dict[str, Any] | None = None,
        operator_confirmed_discontinuity: bool = False,
    ) -> dict[str, Any]:
        before = self.position_store.load()
        matches = [row for row in before if str(row.get("order_id")) == str(order_id)]
        if len(matches) != 1:
            raise RuntimeError("expected exactly one local position for quarantine")
        dynamic = matches[0].get("exit_mode") == "close_below_ema50"
        if audit is not None and str(audit.get("order_id")) != str(order_id):
            raise RuntimeError("orphan audit order ID mismatch")
        if dynamic and not operator_confirmed_discontinuity:
            raise RuntimeError("EMA quarantine requires operator confirmation of account discontinuity")
        # Never trust a cached or caller-supplied eligible result for mutation.
        before_states = {
            name: store.load() for name, store in self.state_stores.items()
            if store.path.is_file()
        } if dynamic else {}
        result = self.audit(order_id=str(order_id))
        if result.get("eligible_for_quarantine") is not True:
            raise RuntimeError("Spot position is not eligible for exchange-history-lost quarantine")
        evidence = result.get("evidence")
        if not isinstance(evidence, dict):
            raise RuntimeError("orphan audit is missing evidence")
        if dynamic:
            if before != self.position_store.load() or before_states != {
                name: store.load() for name, store in self.state_stores.items()
                if store.path.is_file()
            }:
                raise RuntimeError("local state changed during EMA audit; stop writers and retry")
            evidence = {**evidence, "operator_confirmed_discontinuity": True}
        return self.position_store.mark_exchange_history_lost(
            str(order_id),
            reason=reason,
            evidence=evidence,
        )
