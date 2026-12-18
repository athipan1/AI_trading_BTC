from decimal import Decimal

import pytest

from app.auto_trading.legacy_futures_drain import classify

READY = {"halted": False, "order_attempt": {"status": "FINALIZED"}}
OPEN = {
    "status": "OPEN", "symbol": "BTC/USDT", "strategy_id": "triple_ema_short",
    "side": "sell", "quantity": 0.001, "stop_loss": 48000, "take_profit": 42000,
}


def test_active_short_requires_monitor() -> None:
    result = classify([OPEN], READY, (Decimal("0.001"), 0, 0))
    assert result["stage"] == "ACTIVE_SHORT_OBSERVED"
    assert result["protection"] == "SOFTWARE_LEVELS_ONLY"


@pytest.mark.parametrize("snapshot", [
    (Decimal("0"), 0, 0), (Decimal("0.002"), 0, 0),
    (Decimal("0.001"), 1, 0), (Decimal("0.001"), 0, 1),
])
def test_mismatch_or_orders_block(snapshot: tuple[Decimal, int, int]) -> None:
    assert classify([OPEN], READY, snapshot)["stage"] == "BLOCKED"


def test_flat_requires_reconciled_close() -> None:
    flat = (Decimal(0), 0, 0)
    assert classify([], READY, flat)["stage"] == "FLAT_OBSERVED"
    assert classify([{"status": "CLOSED"}], READY, flat)["stage"] == "BLOCKED"
    closed = {"status": "CLOSED", "reconciliation_status": "RECONCILED"}
    assert classify([closed], READY, flat)["stage"] == "FLAT_OBSERVED"


def test_halt_blocks_even_when_flat() -> None:
    assert classify([], {**READY, "halted": True}, (Decimal(0), 0, 0))["stage"] == "BLOCKED"
