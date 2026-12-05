from __future__ import annotations

from pathlib import Path

import pytest

from app.auto_trading.futures_short_engine import FuturesShortAutoTrader
from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.state_store import AutoTradeStateStore, AutoTradingHalted
from app.execution.binance_futures_testnet import (
    BinanceFuturesEntryValidationError,
    BinanceFuturesTestnetBroker,
    FuturesMarketShortPlan,
)
from app.models import Candle
from app.monitoring.position_store import PositionStore
from app.risk.engine import RiskEngine
from app.strategies.triple_ema_short import TripleEMAShortStrategy


def _bearish_candles() -> list[Candle]:
    closes = [120.0] * 150 + [110.0] * 30 + [100.0] * 20 + [98.0]
    return [
        Candle(
            timestamp_ms=index * 3_600_000,
            open=close,
            high=close + 1,
            low=close - 1,
            close=close,
            volume=1.0,
        )
        for index, close in enumerate(closes)
    ]


class FakeFuturesBroker:
    def __init__(self) -> None:
        self.order_calls = 0

    def fetch_closed_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
    ) -> list[Candle]:
        return _bearish_candles()

    def account_snapshot(self, symbol: str) -> dict[str, float]:
        return {
            "margin_balance_usdt": 5_000.0,
            "available_balance_usdt": 5_000.0,
        }

    def minimum_entry_notional(self, symbol: str) -> float:
        return 50.0

    def place_market_short(self, symbol: str, notional_usdt: float) -> dict:
        self.order_calls += 1
        raise AssertionError("order must not be submitted below minimum notional")


def test_demo_broker_rejects_hard_cap_below_entry_minimum() -> None:
    with pytest.raises(ValueError, match="at least 50.00 USDT"):
        BinanceFuturesTestnetBroker("key", "secret", max_order_notional_usdt=25.0)


def test_market_min_notional_never_below_demo_floor() -> None:
    market = {
        "filters": [
            {"filterType": "MIN_NOTIONAL", "notional": "5"},
        ]
    }
    minimum = BinanceFuturesTestnetBroker._market_min_notional(market)
    assert float(minimum) == 50.0


def test_short_entry_below_minimum_is_skipped_without_order_attempt(tmp_path: Path) -> None:
    broker = FakeFuturesBroker()
    state_store = AutoTradeStateStore(tmp_path / "short-state.json")
    trader = FuturesShortAutoTrader(
        broker=broker,  # type: ignore[arg-type]
        strategy=TripleEMAShortStrategy(),
        risk_engine=RiskEngine(risk_per_trade_pct=0.005),
        position_store=PositionStore(tmp_path / "positions.json"),
        state_store=state_store,
        notifier=None,
        entry_notional_usdt=40.0,
        candle_limit=201,
    )

    result = trader.run_once()

    assert result["event"] == "ENTRY_SKIPPED_MIN_NOTIONAL"
    assert result["minimum_notional_usdt"] == 50.0
    assert broker.order_calls == 0
    state = state_store.load()
    assert state["halted"] is False
    assert state["order_attempt"] is None


class RoundingRejectBroker(FakeFuturesBroker):
    def __init__(self) -> None:
        super().__init__()
        self.prepare_calls = 0
        self.submit_calls = 0

    def prepare_market_short(self, symbol: str, notional_usdt: float) -> object:
        self.prepare_calls += 1
        raise BinanceFuturesEntryValidationError(
            "rounded Futures quantity falls below minimum entry notional; "
            "increase requested notional slightly"
        )

    def submit_market_short(self, plan: object) -> dict:
        self.submit_calls += 1
        raise AssertionError("submit must not be reached after pre-submit validation failure")


def test_rounded_min_notional_failure_does_not_create_uncertain_attempt(
    tmp_path: Path,
) -> None:
    broker = RoundingRejectBroker()
    state_store = AutoTradeStateStore(tmp_path / "short-state.json")
    trader = FuturesShortAutoTrader(
        broker=broker,  # type: ignore[arg-type]
        strategy=TripleEMAShortStrategy(),
        risk_engine=RiskEngine(risk_per_trade_pct=0.005),
        position_store=PositionStore(tmp_path / "positions.json"),
        state_store=state_store,
        notifier=None,
        entry_notional_usdt=55.0,
        candle_limit=201,
    )

    result = trader.run_once()

    assert result["event"] == "ENTRY_SKIPPED_MIN_NOTIONAL"
    assert "rounded Futures quantity" in result["validation_error"]
    assert broker.prepare_calls == 1
    assert broker.submit_calls == 0

    state = state_store.load()
    assert state["halted"] is False
    assert state["halt_reason"] is None
    assert state["order_attempt"] is None
    assert state["last_processed_candle_ms"] == _bearish_candles()[-1].timestamp_ms


class SubmitFailureBroker(FakeFuturesBroker):
    def __init__(self) -> None:
        super().__init__()
        self.submit_calls = 0

    def prepare_market_short(
        self,
        symbol: str,
        notional_usdt: float,
    ) -> FuturesMarketShortPlan:
        return FuturesMarketShortPlan(
            symbol=symbol,
            exchange_symbol="BTCUSDT",
            quantity=BinanceFuturesTestnetBroker.MIN_ENTRY_NOTIONAL_USDT / 100_000,
            reference_price=100_000.0,
            requested_notional_usdt=notional_usdt,
        )

    def submit_market_short(self, plan: FuturesMarketShortPlan) -> dict:
        self.submit_calls += 1
        raise RuntimeError("simulated network uncertainty after submit begins")


def test_submit_failure_after_attempt_begins_still_halts_fail_closed(
    tmp_path: Path,
) -> None:
    broker = SubmitFailureBroker()
    state_store = AutoTradeStateStore(tmp_path / "short-state.json")
    trader = FuturesShortAutoTrader(
        broker=broker,  # type: ignore[arg-type]
        strategy=TripleEMAShortStrategy(),
        risk_engine=RiskEngine(risk_per_trade_pct=0.005),
        position_store=PositionStore(tmp_path / "positions.json"),
        state_store=state_store,
        notifier=None,
        entry_notional_usdt=55.0,
        candle_limit=201,
    )

    with pytest.raises(
        AutoTradingHalted,
        match="SHORT submission failed after local attempt began",
    ):
        trader.run_once()

    assert broker.submit_calls == 1
    state = state_store.load()
    assert state["halted"] is True
    assert state["order_attempt"]["status"] == "UNCERTAIN"
    assert "Binance Futures demo" in state["halt_reason"]


class DrainFuturesBroker(SubmitFailureBroker):
    def __init__(self) -> None:
        super().__init__()
        self.price = 100_000.0
        self.close_calls = 0

    def current_price(self, symbol: str) -> float:
        return self.price

    def submit_market_short(self, plan: FuturesMarketShortPlan) -> dict:
        self.submit_calls += 1
        return {"order_id": "short-1", "average": self.price, "filled": 0.001}

    def close_market_short(self, symbol: str, quantity: float) -> dict:
        self.close_calls += 1
        return {"order_id": "close-1", "average": self.price, "filled": quantity}


@pytest.mark.parametrize("mode", ["DRAIN", "UNAVAILABLE"])
def test_drain_blocks_short_but_preserves_stop_and_exit(tmp_path: Path, mode: str) -> None:
    broker = DrainFuturesBroker()
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    gate.resume()
    trader = FuturesShortAutoTrader(
        broker=broker,  # type: ignore[arg-type]
        strategy=TripleEMAShortStrategy(),
        risk_engine=RiskEngine(risk_per_trade_pct=0.005),
        position_store=PositionStore(tmp_path / "positions.json"),
        state_store=AutoTradeStateStore(tmp_path / "short-state.json"),
        notifier=None,
        entry_notional_usdt=55.0,
        candle_limit=201,
        maintenance_gate=gate,
    )
    assert trader.run_once()["event"] == "SHORT_FILLED"
    if mode == "DRAIN":
        gate.enable()
    else:
        (gate.directory / "mode").unlink()
    pos = trader.position_store.active_positions()[0]
    broker.price = float(pos["stop_loss"]) + 1
    assert trader.run_once()["event"] == "SHORT_CLOSED"
    assert broker.close_calls == 1
    signal, _ = trader.strategy.analyze_with_diagnostic(_bearish_candles(), "BTC/USDT", "1h")
    plan = broker.prepare_market_short("BTC/USDT", 55.0)
    result = trader._enter_short(signal=signal, candle_ms=999, order_plan=plan)
    assert result["event"] == "MAINTENANCE_ENTRY_BLOCKED"
    assert result["maintenance_mode"] == mode
    assert broker.submit_calls == 1
    assert trader.position_store.count_active() == 0
