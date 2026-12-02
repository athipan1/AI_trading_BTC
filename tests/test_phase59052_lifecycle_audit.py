from pathlib import Path
from unittest.mock import Mock

from app.monitoring.position_store import PositionStore
from app.monitoring.spot_orphan_recovery import SpotOrphanAuditService
from scripts.audit_spot_dynamic_lifecycle import audit_positions


def test_dynamic_audit_is_read_only_and_never_authorizes_recovery(tmp_path: Path) -> None:
    store = PositionStore(tmp_path / "positions.json")
    for order_id, strategy, mode in [
        ("1", "triple_ema", "close_below_ema50"),
        ("2", "baseline", "fixed_tp_sl"),
    ]:
        store.add_long_position(
            order_id=order_id, symbol="BTC/USDT", entry_price=100,
            quantity=0.1, take_profit=None, stop_loss=90,
            strategy_id=strategy, exit_mode=mode,
        )
        store.mark_triggered(order_id, "SL_HIT", 89)
    before = store.path.read_bytes()
    service = Mock(spec=SpotOrphanAuditService)
    service.audit.return_value = {
        "eligible_for_quarantine": False,
        "evidence": {"entry_order_lookup": "NOT_FOUND", "entry_fill_count": 0},
    }

    reports = audit_positions(store, service)
    assert len(reports) == 1
    assert reports[0]["state"] == "MANUAL_RECONCILIATION_REQUIRED"
    assert reports[0]["audit_complete"] is True
    assert reports[0]["mutation_performed"] is False
    assert reports[0]["order_sent"] is False
    service.audit.assert_called_once_with(order_id="1")
    service.quarantine.assert_not_called()
    assert store.path.read_bytes() == before

    service.audit.side_effect = RuntimeError("sensitive remote error")
    reports = audit_positions(store, service)
    assert reports[0]["audit_complete"] is False
    assert reports[0]["error_type"] == "RuntimeError"
    assert "sensitive remote error" not in str(reports)
    assert store.path.read_bytes() == before
