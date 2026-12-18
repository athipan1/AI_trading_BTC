from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.auto_trading.futures_short_engine import FuturesShortAutoTrader
from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.state_store import AutoTradeStateStore
from app.models import TradeAction


def trader_fixture(tmp_path: Path) -> FuturesShortAutoTrader:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    broker = Mock()
    broker.fetch_closed_candles.return_value = [SimpleNamespace(timestamp_ms=123)]
    strategy = Mock()
    strategy.min_candles = 1
    strategy.strategy_id = "triple_ema_short"
    strategy.analyze_with_diagnostic.return_value = (SimpleNamespace(action=TradeAction.SHORT), Mock())
    state = Mock(spec=AutoTradeStateStore)
    state.last_processed_candle_ms.return_value = 0
    positions = Mock()
    positions.active_positions.return_value = []
    return FuturesShortAutoTrader(
        broker=broker, strategy=strategy, risk_engine=Mock(), position_store=positions,
        state_store=state, notifier=None, maintenance_gate=gate,
    )


@pytest.mark.parametrize("mode", ["DRAIN", "UNAVAILABLE", "BUSY"])
def test_entry_preparation_fenced(tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    trader = trader_fixture(tmp_path)
    monkeypatch.setattr(trader.maintenance_gate, "status", lambda: mode)
    result = trader.run_once()
    assert result["event"] == "MAINTENANCE_ENTRY_BLOCKED"
    trader.broker.account_snapshot.assert_not_called()
    trader.broker.prepare_market_short.assert_not_called()
    trader.broker.submit_market_short.assert_not_called()
    assert trader.state_store.mark_candle_processed.called == (mode == "DRAIN")


@pytest.mark.parametrize("price,reason", [(48001, "SL_HIT"), (41999, "TP_HIT")])
def test_protective_exit_bypasses_entry_fence(
    tmp_path: Path, price: float, reason: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    trader = trader_fixture(tmp_path)
    position = {"stop_loss": 48000, "take_profit": 42000}
    trader.position_store.active_positions.return_value = [position]
    trader.broker.current_price.return_value = price
    close = Mock(return_value={"event": "SHORT_CLOSED"})
    monkeypatch.setattr(trader, "_close_short", close)
    monkeypatch.setattr(trader.maintenance_gate, "status", Mock(side_effect=AssertionError("entry gate")))
    assert trader.run_once()["event"] == "SHORT_CLOSED"
    close.assert_called_once_with(position=position, reason=reason, candle_ms=123)
    trader.broker.submit_market_short.assert_not_called()


def test_final_gate_rechecks_after_preparation(tmp_path: Path) -> None:
    trader = trader_fixture(tmp_path)
    result = trader._enter_short(signal=Mock(), candle_ms=123, order_plan=Mock())
    assert result["event"] == "MAINTENANCE_ENTRY_BLOCKED"
    trader.broker.submit_market_short.assert_not_called()
    trader.state_store.begin_order_attempt.assert_not_called()
