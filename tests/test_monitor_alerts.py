from __future__ import annotations

from app.monitoring.position_store import PositionStore
from scripts.monitor_binance_testnet_positions import check_once


class FakeBroker:
    def current_price(self, symbol: str) -> float:
        assert symbol == "BTC/USDT"
        return 51_010.0

    def account_snapshot(self, symbol: str) -> dict:
        assert symbol == "BTC/USDT"
        return {
            "quote_total": 990.0,
            "estimated_portfolio_value_quote": 1001.0,
            "open_orders_count": 0,
        }


class FakeNotifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_text(self, text: str) -> dict:
        self.messages.append(text)
        return {"sent": True, "status_code": 200}


def test_tp_hit_sends_one_notification_and_stops_monitoring(tmp_path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    store.add_long_position(
        order_id="123",
        symbol="BTC/USDT",
        entry_price=50_000,
        quantity=0.0002,
        take_profit=51_000,
        stop_loss=49_500,
        exit_mode="software_tp_sl",
    )
    notifier = FakeNotifier()
    broker = FakeBroker()

    events = check_once(broker, notifier, store)
    assert events[0]["event"] == "TP_HIT"
    assert len(notifier.messages) == 1
    assert "🎯 ถึง TP" in notifier.messages[0]
    assert store.count_active() == 0

    second_events = check_once(broker, notifier, store)
    assert second_events == []
    assert len(notifier.messages) == 1


class FailIfCalledBroker:
    def current_price(self, symbol: str) -> float:
        raise AssertionError("fixed_tp_sl monitor must not query live price")

    def account_snapshot(self, symbol: str) -> dict:
        raise AssertionError("fixed_tp_sl monitor must not emit legacy level-hit alerts")


def test_fixed_tp_sl_is_observe_only_and_does_not_advance_lifecycle(tmp_path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    store.add_long_position(
        order_id="fixed-1",
        symbol="BTC/USDT",
        entry_price=50_000,
        quantity=0.0002,
        take_profit=51_000,
        stop_loss=49_500,
        strategy_id="baseline",
        exit_mode="fixed_tp_sl",
    )
    notifier = FakeNotifier()

    events = check_once(FailIfCalledBroker(), notifier, store)

    saved = store.load()[0]
    assert events == []
    assert notifier.messages == []
    assert saved["status"] == "OPEN"
    assert saved["triggered_at"] is None
    assert saved["hit_price"] is None

def test_dynamic_exit_without_fixed_tp_stays_open_above_stop(tmp_path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    store.add_long_position(
        order_id="dynamic-1",
        symbol="BTC/USDT",
        entry_price=50_000,
        quantity=0.0002,
        take_profit=None,
        stop_loss=49_500,
        strategy_id="triple_ema",
        exit_mode="close_below_ema50",
    )
    notifier = FakeNotifier()

    events = check_once(FakeBroker(), notifier, store)

    saved = store.load()[0]
    assert events == []
    assert notifier.messages == []
    assert saved["status"] == "OPEN"


class StopHitBroker(FakeBroker):
    def current_price(self, symbol: str) -> float:
        assert symbol == "BTC/USDT"
        return 49_000.0


def test_dynamic_exit_live_price_below_stop_does_not_trigger_or_notify(tmp_path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    store.add_long_position(
        order_id="dynamic-2",
        symbol="BTC/USDT",
        entry_price=50_000,
        quantity=0.0002,
        take_profit=None,
        stop_loss=49_500,
        strategy_id="triple_ema",
        exit_mode="close_below_ema50",
    )
    notifier = FakeNotifier()

    assert check_once(StopHitBroker(), notifier, store) == []
    assert check_once(FailIfCalledBroker(), notifier, store) == []
    assert notifier.messages == []
    assert store.load()[0]["status"] == "OPEN"
    assert store.load()[0]["triggered_at"] is None


def test_legacy_triggered_ema_position_does_not_emit_exit_notification(tmp_path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    store.add_long_position(
        order_id="legacy-ema",
        symbol="BTC/USDT",
        entry_price=50_000,
        quantity=0.0002,
        take_profit=None,
        stop_loss=49_500,
        strategy_id="triple_ema",
        exit_mode="close_below_ema50",
    )
    store.mark_triggered("legacy-ema", "SL_HIT", 49_000.0)
    before = store.load()
    notifier = FakeNotifier()

    assert check_once(FailIfCalledBroker(), notifier, store) == []
    assert notifier.messages == []
    assert store.load() == before
