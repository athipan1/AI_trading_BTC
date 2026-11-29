"""Phase 5.7.6: isolated, fully collateralized H1 portfolio research."""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Any

from app.models import Candle, TradeAction, TradeSignal
from app.research.execution_realism import ExecutionRealismConfig, ExecutionRealismReplay
from app.research.historical_replay import ReplayStrategy


@dataclass(frozen=True)
class PortfolioConfig:
    initial_capital: float = 10_000.0
    risk_per_trade: float = 0.01
    max_total_risk: float = 0.02
    max_gross_exposure: float = 0.9
    max_drawdown: float = 0.10
    max_quantity: float = 1.0

    def __post_init__(self) -> None:
        if not all(math.isfinite(v) and v > 0 for v in asdict(self).values()):
            raise ValueError("portfolio assumptions must be finite and positive")
        if not self.risk_per_trade <= self.max_total_risk <= 1:
            raise ValueError("invalid risk limits")
        if not self.max_gross_exposure <= 1 or not self.max_drawdown < 1:
            raise ValueError("fully collateralized gross cap <= 1 and drawdown < 1 required")
        if self.max_quantity > 1:
            raise ValueError("quantity exceeds Phase 5.7.5 contract")


class PortfolioSimulation(ExecutionRealismReplay):
    """Reuse Phase 5.7.5 fill/trigger semantics, not its independent trade loop.

    Accounting is a synthetic USDT collateral ledger, not a Binance margin account.
    Cash is initial capital plus closed net PnL; equity additionally includes
    open mark PnL less entry fees and accrued static funding. No leverage.
    """

    def __init__(self, execution: ExecutionRealismConfig, portfolio: PortfolioConfig) -> None:
        super().__init__(execution)
        self.portfolio = portfolio

    def _direction(self, position: dict[str, Any]) -> int:
        return 1 if position["side"] == "buy" else -1

    def _open_pnl(self, position: dict[str, Any], price: float, timestamp: int) -> float:
        entry = position["entry_fill_price"]
        qty = position["quantity"]
        elapsed = (timestamp - position["opened_at_ms"]) // self.FUNDING_MS
        direction = self._direction(position)
        funding = elapsed * self.config.funding_rate_per_8h * entry * qty * direction
        return (price - entry) * qty * direction - entry * qty * self.config.fee_rate - funding

    def _gross(self, active: dict[str, dict[str, Any]], price: float) -> float:
        return sum(p["quantity"] * price for p in active.values())

    def _collateral(self, active: dict[str, dict[str, Any]], price: float) -> float:
        return sum(p["quantity"] * max(price, p["entry_fill_price"]) for p in active.values())

    def _risk_unit(self, position: dict[str, Any]) -> float:
        side = "sell" if position["side"] == "buy" else "buy"
        entry = position["entry_fill_price"]
        stop = self._fill(
            position["initial_stop_loss"], side,
            extra_bps=self.config.stop_extra_slippage_bps,
        )
        return abs(entry - stop) + (entry + stop) * self.config.fee_rate

    def _size(
        self, position: dict[str, Any], active: dict[str, dict[str, Any]],
        equity: float, price: float,
    ) -> float:
        if equity <= 0:
            return 0.0
        cfg = self.portfolio
        used = sum(p["reserved_initial_risk_usdt"] for p in active.values())
        budget = min(equity * cfg.risk_per_trade, equity * cfg.max_total_risk - used)
        room = equity * cfg.max_gross_exposure - self._collateral(active, price)
        per_unit = max(position["entry_fill_price"], price)
        # Reserve room for entry fee and immediate adverse fill mark.
        per_unit += (
            position["entry_fill_price"] * self.config.fee_rate
            + abs(position["entry_fill_price"] - price)
        )
        risk_unit = self._risk_unit(position)
        # Entry fee and adverse fill mark also reduce available equity.
        equity_cost = per_unit - max(position["entry_fill_price"], price)
        return max(0.0, min(
            cfg.max_quantity,
            budget / (risk_unit + equity_cost * cfg.max_total_risk),
            equity * cfg.risk_per_trade / (risk_unit + equity_cost * cfg.risk_per_trade),
            room / per_unit,
        ))

    def _settle(
        self, position: dict[str, Any], bar: Candle, reason: str, reference: float,
        gap: bool = False, ambiguous: bool = False,
    ) -> dict[str, Any]:
        # The existing _close contract uses config.quantity, so use an isolated
        # execution instance matching the actual allocated quantity.
        engine = ExecutionRealismReplay(replace(self.config, quantity=position["quantity"]))
        return engine._close(
            position, bar, reason=reason, reference=reference, gap=gap, ambiguous=ambiguous,
        )

    def run(self, candles: list[Candle], strategies: tuple[ReplayStrategy, ...]) -> dict[str, Any]:
        self._validate_bars(candles)
        if not strategies or len({s.strategy_id for s in strategies}) != len(strategies):
            raise ValueError("unique strategy IDs required")
        if len(candles) <= max(s.min_candles for s in strategies):
            raise ValueError("insufficient H1 warmup")
        if any(min(b.open, b.high, b.low, b.close) <= 0 or b.volume < 0 for b in candles):
            raise ValueError("invalid OHLCV domain")
        ordered = sorted(strategies, key=lambda s: s.strategy_id)
        cfg = self.portfolio
        active: dict[str, dict[str, Any]] = {}
        pending: dict[str, tuple[TradeSignal, Candle]] = {}
        exits: set[str] = set()
        trades: list[dict[str, Any]] = []
        rejected: Counter[str] = Counter()
        curve: list[dict[str, Any]] = []
        cash = peak = cfg.initial_capital
        max_dd = 0.0
        halted = False
        halt_at: int | None = None

        def mark(price: float, timestamp: int, stage: str) -> float:
            nonlocal peak, max_dd, halted, halt_at
            equity = cash + sum(self._open_pnl(p, price, timestamp) for p in active.values())
            peak = max(peak, equity)
            dd = (peak - equity) / peak
            max_dd = max(max_dd, dd)
            if not halted and (equity <= 0 or dd >= cfg.max_drawdown):
                halted = True
                halt_at = timestamp
            curve.append({
                "timestamp_ms": timestamp, "stage": stage, "equity_usdt": equity,
                "realized_cash_usdt": cash, "drawdown": dd,
                "gross_exposure_usdt": self._gross(active, price),
                "collateral_reserved_usdt": self._collateral(active, price),
                "reserved_initial_risk_usdt": sum(
                    p["reserved_initial_risk_usdt"] for p in active.values()
                ),
                "open_positions": len(active), "halted": halted,
            })
            return equity

        def settle(
            sid: str, bar: Candle, reason: str, reference: float,
            gap: bool = False, ambiguous: bool = False,
        ) -> None:
            nonlocal cash
            trade = self._settle(active.pop(sid), bar, reason, reference, gap, ambiguous)
            trades.append(trade)
            cash += trade["net_realized_pnl"]
            exits.discard(sid)

        for index, bar in enumerate(candles):
            closed: set[str] = set()
            # First mark the existing positions at the open; gap losses can
            # trip the breaker before any new position consumes capital.
            mark(bar.open, bar.timestamp_ms, "OPEN_BEFORE_EXITS")
            for sid in sorted(active):
                if self._trigger_open_stop(bar, active[sid]):
                    settle(sid, bar, "STOP_GAP", bar.open, True)
                elif sid in exits:
                    settle(sid, bar, "STRATEGY_EXIT", bar.open)
                else:
                    continue
                closed.add(sid)
            equity = mark(bar.open, bar.timestamp_ms, "OPEN_AFTER_EXITS")
            # Stable priority is declared in the report. Do not use this
            # candle's high/low/close or release hypothetical intrabar profits.
            for strategy in ordered:
                sid = strategy.strategy_id
                if sid not in pending:
                    continue
                signal, decision = pending.pop(sid)
                if halted:
                    rejected["CIRCUIT_BREAKER"] += 1
                    continue
                if sid in active or sid in closed:
                    raise ValueError("overlapping pending strategy state")
                position = self._entry(bar, signal, decision, strategy)
                if position is None:
                    rejected["INVALID_BRACKET"] += 1
                    continue
                qty = self._size(position, active, equity, bar.open)
                if qty <= 1e-12:
                    rejected["CAPITAL_OR_RISK_LIMIT"] += 1
                    continue
                position["quantity"] = qty
                position["initial_risk_usdt"] = (
                    abs(position["entry_fill_price"] - position["initial_stop_loss"]) * qty
                )
                position["reserved_initial_risk_usdt"] = self._risk_unit(position) * qty
                active[sid] = position
                equity = mark(bar.open, bar.timestamp_ms, "ENTRY")
            for sid in sorted(active):
                trigger = self._trigger(bar, active[sid])
                if trigger is not None:
                    settle(sid, bar, *trigger)
                    closed.add(sid)
            # Funding timestamps remain the Phase 5.7.5 completed-8h
            # sensitivity at bar buckets, not exchange settlement times.
            mark(bar.close, bar.timestamp_ms, "CLOSE")
            if index == len(candles) - 1:
                continue
            for strategy in ordered:
                sid = strategy.strategy_id
                if index < strategy.min_candles - 1:
                    continue
                signal = strategy.analyze(candles[:index + 1], self.config.symbol, self.config.timeframe)
                if sid in active:
                    if signal.action == TradeAction.EXIT:
                        exits.add(sid)
                elif sid not in closed and signal.action in (TradeAction.BUY, TradeAction.SHORT):
                    pending[sid] = (signal, bar)

        final_equity = curve[-1]["equity_usdt"]
        return {
            "schema_version": "phase576_portfolio_simulation_v1",
            "research_only": True, "trade_execution": False, "promotion_allowed": False,
            "portfolio_config": asdict(cfg), "execution_config": asdict(self.config),
            "allocation_priority": [s.strategy_id for s in ordered],
            "initial_capital_usdt": cfg.initial_capital,
            "final_equity_usdt": final_equity,
            "net_realized_pnl_usdt": cash - cfg.initial_capital,
            "open_mark_pnl_net_usdt": final_equity - cash,
            "return_fraction": final_equity / cfg.initial_capital - 1,
            "max_sampled_drawdown": max_dd,
            "circuit_breaker_latched": halted, "halt_at_ms": halt_at,
            "closed_trades": len(trades), "open_positions": list(active.values()),
            "rejected_entries": dict(rejected),
            "max_gross_exposure_usdt": max(p["gross_exposure_usdt"] for p in curve),
            "trades": trades, "equity_curve": curve,
            "limits": [
                "Fully collateralized synthetic long/short, no real margin or liquidation engine",
                "Fixed initial SL is a stress assumption for Triple EMA Long",
                "Sampled open/close equity, not true intrabar maximum drawdown",
                "Risk budget includes ordinary stop costs, not guaranteed gap loss or funding",
                "Existing positions are not force-closed by the latched entry breaker",
                "Open trades marked, not fabricated as closed",
                "No lot size, market impact, partial fills or venue-specific exchange rules",
            ],
        }
