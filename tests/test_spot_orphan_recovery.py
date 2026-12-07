from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.auto_trading.historical_orphan_integrity import inspect_positions, quarantine_issues
from app.auto_trading.maintenance import POSITION_FILES
from app.auto_trading.state_store import AutoTradeStateStore
from app.monitoring.binance_fill_reconciler import PositionFillReconciler
from app.monitoring.position_store import PositionStore
from app.monitoring.spot_orphan_recovery import SpotOrphanAuditService
from app.research.trade_dataset import ResearchTradeDatasetProjection


class FakeBroker:
    def __init__(
        self,
        *,
        entry_order_exists: bool = False,
        entry_fill_exists: bool = False,
        protective_order_exists: bool = False,
    ) -> None:
        self.entry_order_exists = entry_order_exists
        self.entry_fill_exists = entry_fill_exists
        self.protective_order_exists = protective_order_exists

    @staticmethod
    def _symbol_parts(symbol: str) -> tuple[str, str, str]:
        assert symbol == "BTC/USDT"
        return "BTCUSDT", "BTC", "USDT"

    def _request(self, method, path, params=None, signed=False):
        assert method == "GET"
        if path == "/api/v3/order":
            if self.entry_order_exists:
                return {
                    "orderId": int(params["orderId"]),
                    "symbol": "BTCUSDT",
                    "status": "FILLED",
                }
            raise RuntimeError(
                "Binance Testnet API error HTTP 400: "
                "code=-2013 msg=Order does not exist."
            )

        if path == "/api/v3/myTrades":
            if self.entry_fill_exists:
                return [
                    {
                        "id": 1,
                        "orderId": int(params.get("orderId", 9324710)),
                        "price": "86629.86",
                        "qty": "0.00011",
                        "quoteQty": "9.5292846",
                    }
                ]
            return []

        if path == "/api/v3/allOrders":
            rows = []
            if self.entry_order_exists:
                rows.append(
                    {
                        "orderId": 9324710,
                        "clientOrderId": "entry-9324710",
                        "status": "FILLED",
                    }
                )
            if self.protective_order_exists:
                rows.append(
                    {
                        "orderId": 9324800,
                        "clientOrderId": "protect-9324710-sl",
                        "status": "CANCELED",
                    }
                )
            return rows

        if path == "/api/v3/openOrders":
            if self.protective_order_exists:
                return [
                    {
                        "orderId": 9324801,
                        "clientOrderId": "protect-9324710-tp",
                        "status": "NEW",
                    }
                ]
            return []

        raise AssertionError(f"unexpected request path: {path}")

    def account_snapshot(self, symbol: str) -> dict:
        assert symbol == "BTC/USDT"
        return {
            "base_total": 1.0,
            "quote_total": 10_000.0,
            "reference_price": 83_030.45,
            "open_orders_count": 0,
        }


def local_store(tmp_path: Path) -> PositionStore:
    store = PositionStore(tmp_path / "positions.json")
    position = store.add_long_position(
        order_id="9324710",
        symbol="BTC/USDT",
        entry_price=86_629.86,
        quantity=0.00011,
        take_profit=87_439.84,
        stop_loss=86_224.86,
        strategy_id="baseline",
        exit_mode="fixed_tp_sl",
    )
    store.reconcile_fills(
        "9324710",
        entry_fills={
            "order_id": "9324710",
            "average_price": 86_629.86,
            "filled_quantity": 0.00011,
            "fill_count": 1,
            "commission_by_asset": {},
            "commission_quote_equivalent": 0.0,
        },
        exit_fills=None,
        source="historical_test_fixture",
    )
    store.mark_triggered(position["order_id"], "SL_HIT", 86_218.0)
    return store


def test_orphan_audit_requires_complete_exchange_history_absence(tmp_path: Path) -> None:
    store = local_store(tmp_path)
    service = SpotOrphanAuditService(
        broker=FakeBroker(),  # type: ignore[arg-type]
        position_store=store,
    )

    audit = service.audit(order_id="9324710")

    assert audit["eligible_for_quarantine"] is True
    assert audit["checks"] == {
        "local_unresolved": True,
        "fixed_tp_sl": True,
        "no_recorded_exit": True,
        "no_realized_pnl": True,
        "entry_order_not_found": True,
        "entry_order_absent_from_history": True,
        "entry_fills_absent": True,
        "protective_history_absent": True,
        "open_protective_orders_absent": True,
    }
    evidence = audit["evidence"]
    assert evidence["entry_order_lookup"] == "NOT_FOUND"
    assert evidence["entry_fill_count"] == 0
    assert evidence["protective_history_count"] == 0
    assert evidence["account_snapshot"]["base_total"] == 1.0


@pytest.mark.parametrize(
    "broker",
    [
        FakeBroker(entry_order_exists=True),
        FakeBroker(entry_fill_exists=True),
        FakeBroker(protective_order_exists=True),
    ],
)
def test_orphan_audit_refuses_when_exchange_lineage_still_exists(
    tmp_path: Path,
    broker: FakeBroker,
) -> None:
    store = local_store(tmp_path)
    service = SpotOrphanAuditService(
        broker=broker,  # type: ignore[arg-type]
        position_store=store,
    )

    audit = service.audit(order_id="9324710")

    assert audit["eligible_for_quarantine"] is False
    with pytest.raises(RuntimeError, match="not eligible"):
        service.quarantine(
            order_id="9324710",
            reason="must not quarantine while exchange lineage exists",
            audit=audit,
        )


def test_orphan_quarantine_preserves_entry_audit_without_fake_close(tmp_path: Path) -> None:
    store = local_store(tmp_path)
    service = SpotOrphanAuditService(
        broker=FakeBroker(),  # type: ignore[arg-type]
        position_store=store,
    )
    audit = service.audit(order_id="9324710")

    position = service.quarantine(
        order_id="9324710",
        reason="current testnet account no longer exposes historical exchange lineage",
        audit=audit,
    )

    assert position["status"] == "ORPHANED"
    assert position["reconciliation_status"] == "EXCHANGE_HISTORY_LOST"
    assert position["entry_fill_price"] == 86_629.86
    assert position["exit_order_id"] is None
    assert position["exit_price"] is None
    assert position["gross_realized_pnl"] is None
    assert position["net_realized_pnl"] is None
    assert position["closed_at"] is None
    assert position["orphaned_evidence"]["entry_order_lookup"] == "NOT_FOUND"



class FailFillSource:
    source_name = "must_not_be_called"

    def fetch_order_fills(self, symbol: str, order_id: str):
        raise AssertionError("orphaned exchange-history-lost positions must be terminal")


def test_orphaned_position_is_terminal_for_fill_reconciliation(tmp_path: Path) -> None:
    store = local_store(tmp_path)
    service = SpotOrphanAuditService(
        broker=FakeBroker(),  # type: ignore[arg-type]
        position_store=store,
    )
    audit = service.audit(order_id="9324710")
    service.quarantine(
        order_id="9324710",
        reason="exchange history unavailable",
        audit=audit,
    )

    result = PositionFillReconciler(
        position_store=store,
        fill_source=FailFillSource(),
        retry_delays=(0.0,),
    ).reconcile_all()

    assert result["positions_seen"] == 1
    assert result["skipped"] == 1
    assert result["attempts"] == 0
    assert result["error_count"] == 0



def ema_service(tmp_path: Path) -> tuple[SpotOrphanAuditService, PositionStore, FakeBroker]:
    store = local_store(tmp_path)
    positions = store.load()
    positions[0].update(strategy_id="triple_ema", exit_mode="close_below_ema50", take_profit=None)
    store.save(positions)
    baseline = AutoTradeStateStore(tmp_path / "baseline.json")
    baseline.save(baseline.load())
    ema = AutoTradeStateStore(tmp_path / "ema.json")
    ema.begin_order_attempt(action="BUY", symbol="BTC/USDT", reason="TRIPLE_EMA_BUY", candle_ms=1)
    ema.mark_order_acknowledged("9324710")
    ema.finalize_order_attempt()
    broker = FakeBroker()
    service = SpotOrphanAuditService(
        broker=broker,  # type: ignore[arg-type]
        position_store=store,
        state_stores={"baseline": baseline, "triple_ema": ema},
    )
    return service, store, broker


def test_ema_quarantine_requires_confirmation_and_preserves_history(tmp_path: Path) -> None:
    service, store, _ = ema_service(tmp_path)
    before = store.load()
    state_before = {name: state.load() for name, state in service.state_stores.items()}
    audit = service.audit(order_id="9324710")
    assert audit["eligible_for_quarantine"] is True
    assert audit["evidence"]["reset_proven"] is False
    assert store.load() == before
    with pytest.raises(RuntimeError, match="operator confirmation"):
        service.quarantine(order_id="9324710", reason="test", audit=audit)
    result = service.quarantine(
        order_id="9324710", reason="confirmed account discontinuity",
        audit=audit, operator_confirmed_discontinuity=True,
    )
    assert result["status"] == "ORPHANED"
    assert result["reconciliation_status"] == "EXCHANGE_HISTORY_LOST"
    assert result["orphaned_evidence"]["operator_confirmed_discontinuity"] is True
    for key in ("entry_fill_price", "entry_filled_quantity", "triggered_at", "hit_price"):
        assert result[key] == before[0][key]
    for key in ("exit_order_id", "exit_price", "net_realized_pnl", "gross_realized_pnl", "closed_at"):
        assert result[key] is None
    assert store.unresolved_positions("BTC/USDT", strategy_id="triple_ema") == []
    assert {name: state.load() for name, state in service.state_stores.items()} == state_before
    summary = PositionFillReconciler(
        position_store=store, fill_source=FailFillSource(), retry_delays=(0.0,),
    ).reconcile_all()
    assert summary["skipped"] == 1
    assert summary["attempts"] == 0
    dataset = ResearchTradeDatasetProjection.build(store.load())
    assert dataset["rows"] == []
    assert dataset["metadata"]["qualified_trades"] == 0
    assert dataset["metadata"]["exclusion_reason_counts"]["NOT_RECONCILED_CLOSED"] == 1


@pytest.mark.parametrize("attempt_status", ["SUBMITTING", "ACKED", "UNCERTAIN", "UNKNOWN"])
def test_ema_rejects_unfinished_or_unknown_attempt(tmp_path: Path, attempt_status: str) -> None:
    service, store, _ = ema_service(tmp_path)
    state = service.state_stores["triple_ema"]
    payload = state.load()
    payload["order_attempt"]["status"] = attempt_status
    state.save(payload)
    before = store.load()
    assert service.audit(order_id="9324710")["eligible_for_quarantine"] is False
    with pytest.raises(RuntimeError, match="not eligible"):
        service.quarantine(
            order_id="9324710", reason="test", operator_confirmed_discontinuity=True,
        )
    assert store.load() == before


@pytest.mark.parametrize("change", ["missing_state", "wrong_order", "halted", "other_position", "exit_fill"])
def test_ema_rejects_unsafe_local_evidence(tmp_path: Path, change: str) -> None:
    service, store, _ = ema_service(tmp_path)
    if change == "missing_state":
        service.state_stores["baseline"].path.unlink()
    elif change == "wrong_order":
        state = service.state_stores["triple_ema"]
        payload = state.load()
        payload["order_attempt"]["order_id"] = "other"
        state.save(payload)
    elif change == "halted":
        service.state_stores["baseline"].halt("test")
    elif change == "other_position":
        store.add_long_position(
            order_id="other", symbol="BTC/USDT", entry_price=100.0,
            quantity=0.1, take_profit=104.0, stop_loss=98.0,
            strategy_id="baseline", exit_mode="fixed_tp_sl",
        )
    else:
        positions = store.load()
        positions[0]["exit_fill_count"] = 1
        store.save(positions)
    assert service.audit(order_id="9324710")["eligible_for_quarantine"] is False


@pytest.mark.parametrize("field", ["entry_order_exists", "entry_fill_exists", "protective_order_exists"])
def test_ema_fresh_audit_rejects_changed_exchange_evidence(tmp_path: Path, field: str) -> None:
    service, store, broker = ema_service(tmp_path)
    before = store.load()
    audit = service.audit(order_id="9324710")
    assert audit["eligible_for_quarantine"] is True
    setattr(broker, field, True)
    with pytest.raises(RuntimeError, match="not eligible"):
        service.quarantine(
            order_id="9324710", reason="test", audit=audit,
            operator_confirmed_discontinuity=True,
        )
    assert store.load() == before


def test_ema_rejects_nonempty_unrelated_symbol_history(tmp_path: Path, monkeypatch) -> None:
    service, store, broker = ema_service(tmp_path)
    request = broker._request

    def with_history(method, path, params=None, signed=False):
        if path == "/api/v3/allOrders":
            return [{"orderId": 1, "clientOrderId": "unrelated", "status": "FILLED"}]
        return request(method, path, params, signed)

    monkeypatch.setattr(broker, "_request", with_history)
    assert service.audit(order_id="9324710")["eligible_for_quarantine"] is False
    assert store.load()[0]["status"] == "SL_HIT"



def test_ema_rejects_malformed_exchange_payload(tmp_path: Path, monkeypatch) -> None:
    service, store, broker = ema_service(tmp_path)
    request = broker._request

    def malformed(method, path, params=None, signed=False):
        if path == "/api/v3/allOrders":
            return [None]
        return request(method, path, params, signed)

    monkeypatch.setattr(broker, "_request", malformed)
    with pytest.raises(RuntimeError, match="invalid allOrders"):
        service.quarantine(
            order_id="9324710", reason="test", operator_confirmed_discontinuity=True,
        )
    assert store.load()[0]["status"] == "SL_HIT"


@pytest.mark.parametrize("dynamic", [False, True])
def test_historical_integrity_accepts_actual_quarantine_contract(tmp_path: Path, dynamic: bool) -> None:
    if dynamic:
        service, store, _ = ema_service(tmp_path)
    else:
        store = local_store(tmp_path)
        service = SpotOrphanAuditService(
            broker=FakeBroker(),  # type: ignore[arg-type]
            position_store=store,
        )
    row = service.quarantine(
        order_id="9324710", reason="historical audit", operator_confirmed_discontinuity=dynamic,
    )
    before = store.path.read_bytes()
    assert quarantine_issues(row, now=datetime.now(UTC)) == []
    assert store.path.read_bytes() == before
    assert store.load()[0]["status"] == "ORPHANED"


@pytest.mark.parametrize("change,expected", [
    ("missing_check", "AUDIT_CHECKS_INCOMPLETE"),
    ("numeric_check", "AUDIT_CHECKS_INCOMPLETE"),
    ("missing_zero", "EXCHANGE_LINEAGE_INCONSISTENT"),
    ("bool_zero", "EXCHANGE_LINEAGE_INCONSISTENT"),
    ("wrong_order", "AUDIT_IDENTITY_MISMATCH"),
    ("wrong_exchange", "AUDIT_IDENTITY_MISMATCH"),
    ("found_fill", "EXCHANGE_LINEAGE_INCONSISTENT"),
    ("fake_close", "EXIT_OR_PNL_INCONSISTENT"),
    ("missing_pnl", "EXIT_OR_PNL_INCONSISTENT"),
    ("future_audit", "AUDIT_TIMESTAMPS_INVALID"),
    ("missing_confirmation", "EMA_QUARANTINE_EVIDENCE_INCOMPLETE"),
    ("bad_attempt", "EMA_QUARANTINE_EVIDENCE_INCOMPLETE"),
])
def test_historical_integrity_rejects_inconsistent_audit(
    tmp_path: Path, change: str, expected: str,
) -> None:
    service, store, _ = ema_service(tmp_path)
    row = service.quarantine(
        order_id="9324710", reason="historical audit", operator_confirmed_discontinuity=True,
    )
    evidence = row["orphaned_evidence"]
    if change == "missing_check":
        evidence["checks"].pop("entry_order_not_found")
    elif change == "numeric_check":
        evidence["checks"]["entry_order_not_found"] = 1
    elif change == "missing_zero":
        evidence.pop("entry_history_count")
    elif change == "bool_zero":
        evidence["entry_fill_count"] = False
    elif change == "wrong_order":
        evidence["entry_order_id"] = "other"
    elif change == "wrong_exchange":
        evidence["exchange"] = "production"
    elif change == "found_fill":
        evidence["entry_fills_lookup"] = "FOUND"
    elif change == "fake_close":
        row["net_realized_pnl"] = 0
    elif change == "missing_pnl":
        row.pop("net_realized_pnl")
    elif change == "future_audit":
        evidence["audited_at"] = "2999-01-01T00:00:00+00:00"
    elif change == "missing_confirmation":
        evidence.pop("operator_confirmed_discontinuity")
    elif change == "bad_attempt":
        evidence["strategy_states"]["triple_ema"]["order_attempt"]["order_id"] = "other"
    before = store.path.read_bytes()
    assert expected in quarantine_issues(row, now=datetime.now(UTC))
    assert store.path.read_bytes() == before


def test_historical_integrity_counts_and_blocks_only_unverified_orphans(tmp_path: Path) -> None:
    service, store, _ = ema_service(tmp_path)
    row = service.quarantine(
        order_id="9324710", reason="historical audit", operator_confirmed_discontinuity=True,
    )
    spot = PositionStore(tmp_path / POSITION_FILES[0])
    futures = PositionStore(tmp_path / POSITION_FILES[1])
    spot.save([row])
    futures.save([])
    before = spot.path.read_bytes()
    report = inspect_positions(tmp_path)
    assert report["orphaned_clear"] is True
    assert report["stores"][POSITION_FILES[0]]["historical_quarantined"] == 1
    assert report["stores"][POSITION_FILES[0]]["unverified_orphans"] == 0
    assert "9324710" not in str(report)
    assert spot.path.read_bytes() == before
    futures.save([row])
    assert not inspect_positions(tmp_path)["orphaned_clear"]
    futures.save([])
    spot.save([row, row])
    report = inspect_positions(tmp_path)
    assert report["orphaned_clear"] is False
    assert report["stores"][POSITION_FILES[0]]["reason_counts"]["DUPLICATE_ORDER_ID"] == 2
    spot.save([row, {"status": "OTHER"}])
    assert not inspect_positions(tmp_path)["orphaned_clear"]
    spot.path.unlink()
    assert not inspect_positions(tmp_path)["orphaned_clear"]
