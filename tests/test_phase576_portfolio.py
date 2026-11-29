"""Shared capital, timing, accounting and fail-closed regression tests."""
from __future__ import annotations

from dataclasses import replace

import pytest

from app.models import Candle, MarketRegime, TradeAction, TradeSignal
from app.research.execution_realism import ExecutionRealismConfig
from app.research.portfolio_simulation import PortfolioConfig, PortfolioSimulation

HOUR = 3_600_000
EXECUTION = ExecutionRealismConfig(
    fee_rate=0, slippage_bps=0, stop_extra_slippage_bps=0, gap_extra_slippage_bps=0,
)


def bar(i: int, price: float = 100, low: float | None = None, high: float | None = None) -> Candle:
    return Candle(
        timestamp_ms=i * HOUR, open=price, close=price,
        low=price if low is None else low, high=price if high is None else high, volume=1,
    )


class Signal:
    min_candles = 2

    def __init__(self, sid: str, short: bool = False, repeat: bool = False) -> None:
        self.strategy_id = sid
        self.short = short
        self.repeat = repeat

    def analyze(self, candles: list[Candle], symbol: str, timeframe: str) -> TradeSignal:
        entry = len(candles) == 2 or self.repeat
        action = (TradeAction.SHORT if self.short else TradeAction.BUY) if entry else TradeAction.HOLD
        return TradeSignal(
            symbol=symbol, timeframe=timeframe, action=action, confidence=1,
            regime=MarketRegime.BEAR_TREND if self.short else MarketRegime.BULL_TREND,
            entry_price=100, stop_loss=110 if self.short else 90,
            take_profit=80 if self.short else 120,
        )


def test_shared_capital_and_deterministic_priority() -> None:
    cfg = PortfolioConfig(initial_capital=100, risk_per_trade=0.1, max_total_risk=0.2)
    result = PortfolioSimulation(EXECUTION, cfg).run(
        [bar(i) for i in range(4)], (Signal("b", short=True), Signal("a")),
    )
    assert result["allocation_priority"] == ["a", "b"]
    assert result["max_gross_exposure_usdt"] == pytest.approx(90)
    assert result["open_positions"][0]["quantity"] == pytest.approx(0.9)
    assert result["rejected_entries"]["CAPITAL_OR_RISK_LIMIT"] == 1
    assert result["closed_trades"] == 0


def test_risk_sizing_and_stop_first() -> None:
    cfg = PortfolioConfig(initial_capital=100, risk_per_trade=0.01)
    result = PortfolioSimulation(EXECUTION, cfg).run(
        [bar(0), bar(1), bar(2, low=85, high=125), bar(3)], (Signal("a"),),
    )
    trade = result["trades"][0]
    assert trade["opened_at_ms"] == 2 * HOUR
    assert trade["quantity"] == pytest.approx(0.1)
    assert trade["intrabar_sl_tp_ambiguous"]
    assert result["final_equity_usdt"] == pytest.approx(99)
    assert result["max_sampled_drawdown"] == pytest.approx(0.01)


def test_mark_open_position_instead_of_fake_close() -> None:
    cfg = PortfolioConfig(initial_capital=100, risk_per_trade=0.01)
    result = PortfolioSimulation(EXECUTION, cfg).run(
        [bar(0), bar(1), bar(2), bar(3, price=105)], (Signal("a"),),
    )
    assert result["closed_trades"] == 0
    assert result["net_realized_pnl_usdt"] == 0
    assert result["final_equity_usdt"] == pytest.approx(100.5)


def test_gap_trips_latched_breaker_and_still_settles_stop() -> None:
    cfg = PortfolioConfig(initial_capital=100, risk_per_trade=0.05, max_total_risk=0.1,
                          max_drawdown=0.05)
    result = PortfolioSimulation(EXECUTION, cfg).run(
        [bar(0), bar(1), bar(2), bar(3, price=80), bar(4), bar(5), bar(6)],
        (Signal("a", repeat=True),),
    )
    assert result["circuit_breaker_latched"]
    assert result["trades"][0]["exit_reason"] == "STOP_GAP"
    assert result["closed_trades"] == 1
    assert result["final_equity_usdt"] == pytest.approx(90)
    assert result["rejected_entries"]["CIRCUIT_BREAKER"] >= 1


def test_short_and_costs_match_realism_settlement() -> None:
    execution = replace(EXECUTION, fee_rate=0.001, slippage_bps=2)
    cfg = PortfolioConfig(initial_capital=100, risk_per_trade=0.05, max_total_risk=0.1)
    result = PortfolioSimulation(execution, cfg).run(
        [bar(0), bar(1), bar(2, low=75), bar(3)], (Signal("short", short=True),),
    )
    trade = result["trades"][0]
    assert trade["exit_reason"] == "TAKE_PROFIT_INTRABAR"
    assert trade["reserved_initial_risk_usdt"] <= 5
    assert result["final_equity_usdt"] == pytest.approx(100 + trade["net_realized_pnl"])
    assert trade["total_commission_usdt"] > 0


def test_gap_and_duplicate_strategy_ids_fail_closed() -> None:
    simulation = PortfolioSimulation(EXECUTION, PortfolioConfig())
    with pytest.raises(ValueError, match="bar gap"):
        simulation.run([bar(0), bar(1), bar(3)], (Signal("a"),))
    with pytest.raises(ValueError, match="unique strategy"):
        simulation.run([bar(i) for i in range(4)], (Signal("a"), Signal("a")))
    with pytest.raises(ValueError, match="fully collateralized"):
        PortfolioConfig(max_gross_exposure=2)
