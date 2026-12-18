from __future__ import annotations

import copy
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.auto_trading import guarded_spot_recovery as recovery
from app.auto_trading import offline_handoff
from app.auto_trading.maintenance import SPOT_RECOVERY_PENDING, MaintenanceGate
from app.auto_trading.state_store import AutoTradeStateStore
from app.auto_trading.writer_lease import writer_lease
from app.execution.binance_testnet import BinanceTestnetBroker
from app.monitoring.position_store import PositionStore
from app.research.admission import ResearchAdmission
from app.research.trade_dataset import ResearchTradeDatasetProjection

ENTRY = "1829718"
LIST = "60240"
SL = "1829724"
TP = "1829725"
EXIT = "1829999"
QTY = Decimal("0.00021")
FREE = Decimal("1.00021")


class FakeBroker:
    """No HTTP or exchange client is used by these transaction tests."""

    base_url = BinanceTestnetBroker.TESTNET_BASE_URL
    api_key = "fixture-key"
    api_secret = "fixture-secret"
    max_exit_notional_usdt = 100

    def __init__(self) -> None:
        self.price = 44600.0
        self.free = FREE
        self.uid = 123
        self.submissions = 0
        self.timeout_after_submit = False
        self.partial = False
        self.orders: dict[str, dict[str, Any]] = {
            ENTRY: {
                "orderId": int(ENTRY), "symbol": "BTCUSDT", "clientOrderId": "entry",
                "side": "BUY", "status": "FILLED", "executedQty": str(QTY),
                "cummulativeQuoteQty": "9.996",
            },
            SL: {
                "orderId": int(SL), "symbol": "BTCUSDT", "orderListId": int(LIST),
                "clientOrderId": f"protect-{ENTRY}-sl", "side": "SELL", "status": "EXPIRED",
                "type": "STOP_LOSS", "origQty": str(QTY), "executedQty": "0",
                "cummulativeQuoteQty": "0", "stopPrice": "46551.96",
            },
            TP: {
                "orderId": int(TP), "symbol": "BTCUSDT", "orderListId": int(LIST),
                "clientOrderId": f"protect-{ENTRY}-tp", "side": "SELL", "status": "EXPIRED",
                "type": "LIMIT_MAKER", "origQty": str(QTY), "executedQty": "0",
                "cummulativeQuoteQty": "0", "price": "49711.75",
            },
        }
        self.fills: dict[str, list[dict[str, Any]]] = {
            ENTRY: [{
                "orderId": int(ENTRY), "symbol": "BTCUSDT", "id": 1, "isBuyer": True,
                "qty": str(QTY), "price": "47600", "quoteQty": "9.996",
                "commission": "0.01", "commissionAsset": "USDT", "time": 1796641200000,
            }],
            SL: [], TP: [],
        }

    @staticmethod
    def _symbol_parts(symbol: str) -> tuple[str, str, str]:
        assert symbol == "BTC/USDT"
        return "BTCUSDT", "BTC", "USDT"

    @staticmethod
    def _load_market(symbol: str) -> dict[str, Any]:
        assert symbol == "BTC/USDT"
        return {"filters": [
            {"filterType": "LOT_SIZE", "stepSize": "0.00001"},
            {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
        ]}

    @staticmethod
    def _market_step_size(market: dict[str, Any]) -> Decimal:
        return Decimal("0.00001")

    @staticmethod
    def _min_notional(market: dict[str, Any]) -> Decimal:
        return Decimal("5")

    def _book_price(self, symbol: str, side: str) -> Decimal:
        assert symbol == "BTCUSDT" and side == "sell"
        return Decimal(str(self.price))

    def current_price(self, symbol: str) -> float:
        assert symbol == "BTC/USDT"
        return self.price

    def _request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None,
        signed: bool = False,
    ) -> Any:
        assert method == "GET" and signed
        params = params or {}
        if path == "/api/v3/order":
            if "origClientOrderId" in params:
                order = next(item for item in self.orders.values()
                             if item["clientOrderId"] == params["origClientOrderId"])
            else:
                order = self.orders[str(params["orderId"])]
            return copy.deepcopy(order)
        if path == "/api/v3/myTrades":
            return copy.deepcopy(self.fills[str(params["orderId"])])
        if path == "/api/v3/allOrders":
            return copy.deepcopy(list(self.orders.values()))
        if path == "/api/v3/orderList":
            return {
                "orderListId": int(LIST), "symbol": "BTCUSDT", "contingencyType": "OCO",
                "listClientOrderId": f"protect-{ENTRY}", "listStatusType": "ALL_DONE",
                "listOrderStatus": "ALL_DONE", "orders": [
                    {"orderId": int(order_id), "symbol": "BTCUSDT",
                     "clientOrderId": self.orders[order_id]["clientOrderId"]}
                    for order_id in (SL, TP)
                ],
            }
        if path in ("/api/v3/openOrders", "/api/v3/openOrderList"):
            return []
        if path == "/api/v3/account":
            return {"uid": self.uid, "canTrade": True, "balances": [
                {"asset": "BTC", "free": str(self.free), "locked": "0"},
            ]}
        raise AssertionError(path)

    def place_market_sell_quantity(
        self, symbol: str, quantity: float, *, recovery_client_id: str,
    ) -> dict[str, Any]:
        assert symbol == "BTC/USDT" and Decimal(str(quantity)) == QTY
        assert recovery_client_id == f"recovery-{ENTRY}"
        self.submissions += 1
        filled = QTY / 2 if self.partial else QTY
        self.free -= filled
        quote = filled * Decimal("44600")
        self.orders[EXIT] = {
            "orderId": int(EXIT), "symbol": "BTCUSDT", "clientOrderId": recovery_client_id,
            "side": "SELL", "type": "MARKET", "status": "PARTIALLY_FILLED" if self.partial else "FILLED",
            "origQty": str(QTY), "executedQty": str(filled), "cummulativeQuoteQty": str(quote),
        }
        self.fills[EXIT] = [{
            "orderId": int(EXIT), "symbol": "BTCUSDT", "id": 2, "isBuyer": False,
            "qty": str(filled), "price": "44600", "quoteQty": str(quote),
            "commission": "0.01", "commissionAsset": "USDT", "time": 1797580800000,
        }]
        if self.timeout_after_submit:
            raise RuntimeError("simulated timeout after accepted order")
        return {"order_id": EXIT}


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, FakeBroker]:
    root = tmp_path
    MaintenanceGate(recovery.gate_dir(root)).enable()
    ResearchAdmission(root / "state" / "research-maintenance").pause()
    store = PositionStore(root / "state" / recovery.SPOT_STORE)
    position = store.add_long_position(
        order_id=ENTRY, symbol="BTC/USDT", entry_price=47600, quantity=float(QTY),
        take_profit=49711.759, stop_loss=46551.965,
    )
    position["reconciliation_status"] = "ENTRY_RECONCILED"
    store.save([position])
    AutoTradeStateStore(root / "state" / recovery.BASELINE).save({
        "halted": True, "halt_reason": (
            "exchange-side protection could not be established or reconciled; "
            "automation halted: PROTECTION_INCOMPLETE"
        ),
        "halted_at": "2026-12-07T12:45:04+00:00", "last_processed_candle_ms": 1796641200000,
        "order_attempt": {"status": "FINALIZED", "action": "BUY", "symbol": "BTC/USDT", "order_id": ENTRY},
    })
    monkeypatch.setattr(recovery, "assert_offline", lambda root: None)
    return root, FakeBroker()


def test_timeout_after_submit_never_resends_and_reconciles_actual_fills(
    setup: tuple[Path, FakeBroker],
) -> None:
    root, broker = setup
    broker.timeout_after_submit = True
    with pytest.raises(RuntimeError, match="timeout"):
        recovery.submit(root, broker, ENTRY, LIST, QTY, FREE)
    assert recovery.status(root)["stage"] == "SUBMITTING"
    assert recovery.pending(root)
    with pytest.raises(recovery.Blocked, match="ALREADY_EXISTS"):
        recovery.submit(root, broker, ENTRY, LIST, QTY, FREE)
    assert broker.submissions == 1
    result = recovery.reconcile(root, broker)
    assert result["stage"] == "RECONCILED"
    closed = PositionStore(root / "state" / recovery.SPOT_STORE).load()[0]
    assert closed["status"] == "CLOSED"
    assert closed["exit_order_id"] == EXIT
    assert closed["exit_reason"] == recovery.EXIT_REASON
    assert closed["operator_recovery"] is True
    assert closed["reconciliation_status"] == "RECONCILED"
    assert closed["net_realized_pnl"] == pytest.approx(-0.65)
    assert closed["closed_at"] == "2026-12-18T08:00:00+00:00"
    assert AutoTradeStateStore(root / "state" / recovery.BASELINE).load()["halted"] is True
    assert recovery.reconcile(root, broker)["stage"] == "RECONCILED"
    assert broker.submissions == 1
    assert "OPERATOR_RECOVERY_NOT_STRATEGY_EVIDENCE" in (
        ResearchTradeDatasetProjection._row_validation_failures(closed)
    )
    assert recovery.restore(root, broker)["stage"] == "RESTORED"
    state = AutoTradeStateStore(root / "state" / recovery.BASELINE).load()
    assert state["halted"] is False and state["order_attempt"]["order_id"] == ENTRY
    assert state["last_processed_candle_ms"] == 1796641200000
    assert not recovery.pending(root)
    assert MaintenanceGate(recovery.gate_dir(root)).status() == "DRAIN"
    assert ResearchAdmission(root / "state" / "research-maintenance").status() == "DRAIN"


@pytest.mark.parametrize("change", ["price", "quantity", "balance", "other_halt"])
def test_unapproved_boundary_never_submits(setup: tuple[Path, FakeBroker], change: str) -> None:
    root, broker = setup
    qty, free = QTY, FREE
    if change == "price":
        broker.price = 47000
    elif change == "quantity":
        qty += QTY
    elif change == "balance":
        free += QTY
    else:
        store = AutoTradeStateStore(root / "state" / recovery.BASELINE)
        store.halt("unrelated circuit breaker")
    with pytest.raises(recovery.Blocked):
        recovery.submit(root, broker, ENTRY, LIST, qty, free)
    assert broker.submissions == 0 and not recovery.pending(root)


@pytest.mark.parametrize("change", ["partial", "uid", "extra_sell", "unknown_fee"])
def test_incomplete_or_conflicting_exit_never_closes_or_restores(
    setup: tuple[Path, FakeBroker], change: str,
) -> None:
    root, broker = setup
    broker.partial = change == "partial"
    recovery.submit(root, broker, ENTRY, LIST, QTY, FREE)
    if change == "uid":
        broker.uid = 456
    elif change == "extra_sell":
        broker.orders["1830000"] = {"orderId": 1830000, "symbol": "BTCUSDT", "side": "SELL"}
    elif change == "unknown_fee":
        broker.fills[EXIT][0]["commissionAsset"] = "BNB"
    before = (root / "state" / recovery.SPOT_STORE).read_bytes()
    with pytest.raises(recovery.Blocked):
        recovery.reconcile(root, broker)
    with pytest.raises(recovery.Blocked, match="NOT_RECONCILED"):
        recovery.restore(root, broker)
    assert (root / "state" / recovery.SPOT_STORE).read_bytes() == before
    assert recovery.pending(root)
    assert broker.submissions == 1


def test_crash_after_local_close_is_recoverable_without_second_sell(
    setup: tuple[Path, FakeBroker], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, broker = setup
    recovery.submit(root, broker, ENTRY, LIST, QTY, FREE)
    original = recovery.persist

    def fail_after_close(root: Path, row: dict[str, Any]) -> None:
        if row["stage"] == "RECONCILED":
            raise OSError("simulated disk interruption")
        original(root, row)

    monkeypatch.setattr(recovery, "persist", fail_after_close)
    with pytest.raises(OSError):
        recovery.reconcile(root, broker)
    assert recovery.status(root)["stage"] == "COMMIT_READY"
    assert PositionStore(root / "state" / recovery.SPOT_STORE).load()[0]["status"] == "CLOSED"
    monkeypatch.setattr(recovery, "persist", original)
    assert recovery.reconcile(root, broker)["stage"] == "RECONCILED"
    assert broker.submissions == 1


def test_pending_fences_resume_and_spot_writers(setup: tuple[Path, FakeBroker]) -> None:
    root, broker = setup
    recovery.submit(root, broker, ENTRY, LIST, QTY, FREE)
    directory = recovery.gate_dir(root)
    with pytest.raises(ValueError, match="pending"):
        MaintenanceGate(directory).resume()
    with pytest.raises(ValueError, match="pending"):
        ResearchAdmission(root / "state" / "research-maintenance").resume()
    with pytest.raises(offline_handoff.Blocked, match="SPOT_RECOVERY_PENDING"):
        offline_handoff.require_no_pending(directory)
    writer_dir = root / "state" / "trading-writers"
    with writer_lease("spot", directory=writer_dir) as acquired:
        assert not acquired
    with writer_lease("spot-monitor", directory=writer_dir) as acquired:
        assert not acquired
    with writer_lease("spot", directory=writer_dir, recovery=True) as acquired:
        assert acquired
    assert (directory / SPOT_RECOVERY_PENDING).is_file()
