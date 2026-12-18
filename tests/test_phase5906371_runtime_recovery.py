from __future__ import annotations

import copy
import ctypes
import errno
import json
import os
import signal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from app.auto_trading import pidfd
from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.state_store import AutoTradeStateStore, AutoTradingHalted
from app.execution import spot_protection_recovery as recovery
from app.execution.binance_testnet import BinanceTestnetSafetyError
from app.monitoring.runtime_health import trading_log_health
from scripts import run_binance_testnet_auto as spot

ENTRY = "1829718"
LIST_ID = "60240"
SL_ID = "1829724"
TP_ID = "1829725"


class EvidenceBroker:
    """Signed GET fixture for the observed expired zero-fill OCO incident."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.price = 44000.0
        self.orders: dict[str, dict[str, Any]] = {
            ENTRY: {
                "symbol": "BTCUSDT", "orderId": int(ENTRY), "side": "BUY",
                "status": "FILLED", "executedQty": "0.00022000", "clientOrderId": "entry",
            },
            SL_ID: {
                "symbol": "BTCUSDT", "orderId": int(SL_ID), "orderListId": int(LIST_ID),
                "clientOrderId": f"protect-{ENTRY}-sl", "side": "SELL", "type": "STOP_LOSS",
                "status": "EXPIRED", "origQty": "0.00021000", "executedQty": "0.00000000",
                "cummulativeQuoteQty": "0.00000000", "stopPrice": "46551.96000000",
            },
            TP_ID: {
                "symbol": "BTCUSDT", "orderId": int(TP_ID), "orderListId": int(LIST_ID),
                "clientOrderId": f"protect-{ENTRY}-tp", "side": "SELL", "type": "LIMIT_MAKER",
                "status": "EXPIRED", "origQty": "0.00021000", "executedQty": "0.00000000",
                "cummulativeQuoteQty": "0.00000000", "price": "49711.75000000",
            },
        }
        self.fills: dict[str, list[dict[str, Any]]] = {
            ENTRY: [{
                "symbol": "BTCUSDT", "orderId": int(ENTRY), "id": 1, "isBuyer": True,
                "qty": "0.00022000", "commission": "0.00000022", "commissionAsset": "BTC",
            }],
            SL_ID: [],
            TP_ID: [],
        }
        self.oco = {
            "orderListId": int(LIST_ID), "symbol": "BTCUSDT", "contingencyType": "OCO",
            "listClientOrderId": f"protect-{ENTRY}", "listStatusType": "ALL_DONE",
            "listOrderStatus": "ALL_DONE",
            "orders": [
                {
                    "symbol": "BTCUSDT", "orderId": int(order_id),
                    "clientOrderId": self.orders[order_id]["clientOrderId"],
                }
                for order_id in (SL_ID, TP_ID)
            ],
        }
        self.open_orders: list[dict[str, Any]] = []
        self.open_lists: list[dict[str, Any]] = []
        self.account = {"balances": [{"asset": "BTC", "free": "1.00021000", "locked": "0.00000000"}]}

    def _symbol_parts(self, symbol: str) -> tuple[str, str, str]:
        assert symbol == "BTC/USDT"
        return "BTCUSDT", "BTC", "USDT"

    def _load_market(self, symbol: str) -> dict[str, Any]:
        assert symbol == "BTC/USDT"
        return {"filters": [
            {"filterType": "LOT_SIZE", "stepSize": "0.00001"},
            {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
        ]}

    def current_price(self, symbol: str) -> float:
        assert symbol == "BTC/USDT"
        return self.price

    def _request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None,
        signed: bool = False,
    ) -> Any:
        assert method == "GET" and signed
        self.calls.append((method, path))
        params = params or {}
        if path == "/api/v3/order":
            return copy.deepcopy(self.orders[str(params["orderId"])])
        if path == "/api/v3/myTrades":
            return copy.deepcopy(self.fills[str(params["orderId"])])
        if path == "/api/v3/orderList":
            assert params["orderListId"] == int(LIST_ID)
            return copy.deepcopy(self.oco)
        if path == "/api/v3/allOrders":
            assert params == {"symbol": "BTCUSDT", "orderId": int(ENTRY), "limit": 1000}
            return copy.deepcopy(list(self.orders.values()))
        if path == "/api/v3/openOrders":
            return copy.deepcopy(self.open_orders)
        if path == "/api/v3/openOrderList":
            return copy.deepcopy(self.open_lists)
        if path == "/api/v3/account":
            return copy.deepcopy(self.account)
        raise AssertionError(path)


def position() -> dict[str, Any]:
    return {
        "symbol": "BTC/USDT", "side": "buy", "strategy_id": "baseline", "exit_mode": "fixed_tp_sl",
        "status": "OPEN", "order_id": ENTRY, "entry_price": 47605.23,
        "quantity": 0.00021, "take_profit": 49711.75937438797, "stop_loss": 46551.96531280602,
        "reconciliation_status": "ENTRY_RECONCILED",
    }


def test_expired_oco_exact_zero_fill_and_live_stop_breach() -> None:
    broker = EvidenceBroker()
    report = recovery.inspect_expired(broker, position(), LIST_ID)
    assert report["evidence_state"] == "EXPIRED_ZERO_FILL_OBSERVED"
    assert report["price_relation"] == "SL_BREACHED_NOW"
    assert report["entry_net_quantity"] == "0.00021978"
    assert report["free_balance_covers_quantity"] is True
    assert report["inventory_ownership_verified"] is False
    assert report["historical_level_breach_verified"] is False
    assert {leg["order_id"] for leg in report["legs"]} == {SL_ID, TP_ID}
    assert sum(path == "/api/v3/myTrades" for _, path in broker.calls) == 3
    assert all(method == "GET" for method, _ in broker.calls)


@pytest.mark.parametrize("price,relation", [
    (46551.96, "SL_BREACHED_NOW"), (47000, "BETWEEN_LEVELS_NOW"), (49711.75, "TP_BREACHED_NOW"),
])
def test_price_boundaries_are_not_exit_fills(price: float, relation: str) -> None:
    broker = EvidenceBroker()
    broker.price = price
    report = recovery.inspect_expired(broker, position(), LIST_ID)
    assert report["price_relation"] == relation
    assert report["historical_level_breach_verified"] is False


@pytest.mark.parametrize("change,expected", [
    ("partial", "OCO_NOT_EXPIRED_ZERO_FILL"),
    ("unexpected_fill", "OCO_NOT_EXPIRED_ZERO_FILL"),
    ("wrong_list", "OCO_LEG_SCOPE_MISMATCH"),
    ("wrong_qty", "OCO_LEG_SCOPE_MISMATCH"),
    ("wrong_level", "OCO_LEG_SCOPE_MISMATCH"),
    ("active_list", "ORIGINAL_OCO_NOT_TERMINAL"),
    ("other_sell", "OTHER_EXIT_HISTORY"),
    ("open_orders", "OPEN_ORDER_OR_LIST"),
    ("open_lists", "OPEN_ORDER_OR_LIST"),
    ("missing_entry_fill", "ENTRY_FILL_UNVERIFIED"),
    ("nan", "INVALID_AMOUNT"),
])
def test_ambiguous_or_changed_evidence_never_recovers(change: str, expected: str) -> None:
    broker = EvidenceBroker()
    if change == "partial":
        broker.orders[SL_ID]["executedQty"] = "0.00001000"
    elif change == "unexpected_fill":
        broker.fills[SL_ID] = [{"symbol": "BTCUSDT", "orderId": int(SL_ID), "id": 2}]
    elif change == "wrong_list":
        broker.orders[SL_ID]["orderListId"] = 999
    elif change == "wrong_qty":
        broker.orders[SL_ID]["origQty"] = "0.00022000"
    elif change == "wrong_level":
        broker.orders[SL_ID]["stopPrice"] = "46500"
    elif change == "active_list":
        broker.oco["listOrderStatus"] = "EXECUTING"
    elif change == "other_sell":
        broker.orders["1829999"] = {
            "orderId": 1829999, "symbol": "BTCUSDT", "side": "SELL", "status": "FILLED",
        }
    elif change == "open_orders":
        broker.open_orders.append({"orderId": 7})
    elif change == "open_lists":
        broker.open_lists.append({"orderListId": 7})
    elif change == "missing_entry_fill":
        broker.fills[ENTRY] = []
    else:
        broker.orders[SL_ID]["executedQty"] = "NaN"
    with pytest.raises(recovery.EvidenceError, match=expected):
        recovery.inspect_expired(broker, position(), LIST_ID)
    assert all(method == "GET" for method, _ in broker.calls)


def test_manual_fresh_protection_cannot_replace_expired_history() -> None:
    broker = EvidenceBroker()
    with pytest.raises(BinanceTestnetSafetyError, match="historical protection"):
        recovery.assert_no_protection_history(broker, ENTRY, "BTC/USDT")
    del broker.orders[SL_ID]
    del broker.orders[TP_ID]
    recovery.assert_no_protection_history(broker, ENTRY, "BTC/USDT")
    assert all(method == "GET" for method, _ in broker.calls)


def test_manual_history_limit_blocks_even_without_matching_oco() -> None:
    broker = EvidenceBroker()
    broker.orders = {
        str(int(ENTRY) + index): {
            "symbol": "BTCUSDT", "orderId": int(ENTRY) + index, "side": "BUY", "status": "FILLED",
        }
        for index in range(1000)
    }
    with pytest.raises(BinanceTestnetSafetyError):
        recovery.assert_no_protection_history(broker, ENTRY, "BTC/USDT")


def test_local_recovery_report_never_clears_halt_or_sends_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = tmp_path / "state"
    state.mkdir()
    gate = MaintenanceGate(state / "maintenance")
    gate.enable()
    monkeypatch.setattr(recovery, "ROOT", tmp_path)
    monkeypatch.setattr(recovery, "GATE_DIR", gate.directory)
    positions = state / "binance-testnet-positions.json"
    positions.write_text(json.dumps([position()]))
    baseline = state / "binance-testnet-auto-baseline.json"
    baseline.write_text(json.dumps({
        "halted": True, "halt_reason": "PROTECTION_INCOMPLETE",
        "order_attempt": {"status": "FINALIZED", "action": "BUY", "order_id": ENTRY, "symbol": "BTC/USDT"},
    }))
    before = positions.read_bytes(), baseline.read_bytes()
    broker = EvidenceBroker()
    report = recovery.inspect_recovery(broker, ENTRY, LIST_ID)
    assert report["status"] == "EVIDENCE_OBSERVED_REVIEW_REQUIRED"
    assert "ORIGINAL_LEVEL_BREACHED_NOW" in report["blockers"]
    assert "LEGACY_WRITER_AND_ACCOUNT_BOUNDARY_UNVERIFIED" in report["blockers"]
    assert not any(report[key] for key in (
        "order_sent", "state_mutated", "rearm_authorized", "halt_reset_authorized", "restart_authorized",
    ))
    assert (positions.read_bytes(), baseline.read_bytes()) == before
    assert gate.status() == "DRAIN"


def trader(tmp_path: Path, strategy: str, *, halted: bool = False) -> Mock:
    result = Mock()
    result.strategy_id = strategy
    result.state_store = AutoTradeStateStore(tmp_path / f"{strategy}.json")
    if halted:
        result.state_store.halt("incident")
    result.run_once.return_value = {"event": "NO_TRADE", "strategy_id": strategy}
    return result


def test_halt_in_either_strategy_fences_whole_spot_before_execution(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    baseline = trader(tmp_path, "baseline")
    triple = trader(tmp_path, "triple_ema", halted=True)
    path, journal = Mock(), Mock()
    result = spot.run_strategy_cycle([baseline, triple], path, journal, watch=True, latched=False)
    assert result == "MARKET_HALTED"
    baseline.run_once.assert_not_called()
    triple.run_once.assert_not_called()
    path.capture_result.assert_not_called()
    log = tmp_path / "spot-auto.log"
    log.write_text(capsys.readouterr().out)
    assert trading_log_health(log, ("baseline", "triple_ema")) == "ENGINE_ATTENTION"
    with pytest.raises(SystemExit) as exc:
        spot.run_strategy_cycle([baseline, triple], path, journal, watch=False, latched=False)
    assert exc.value.code == 2


def test_mid_cycle_halt_and_in_memory_latch_prevent_other_strategy(tmp_path: Path) -> None:
    baseline, triple = trader(tmp_path, "baseline"), trader(tmp_path, "triple_ema")
    baseline.run_once.side_effect = AutoTradingHalted("protection incomplete")
    path, journal = Mock(), Mock()
    result = spot.run_strategy_cycle([baseline, triple], path, journal, watch=True, latched=False)
    assert result == "MARKET_HALTED"
    triple.run_once.assert_not_called()
    journal.publish_circuit_breaker.assert_called_once()
    baseline.run_once.reset_mock()
    result = spot.run_strategy_cycle([baseline, triple], path, journal, watch=True, latched=True)
    assert result == "MARKET_HALTED"
    baseline.run_once.assert_not_called()
    triple.run_once.assert_not_called()


def test_unknown_attempt_prevents_both_strategies(tmp_path: Path) -> None:
    baseline, triple = trader(tmp_path, "baseline"), trader(tmp_path, "triple_ema")
    state = baseline.state_store.load()
    state["order_attempt"] = {"status": "UNCERTAIN"}
    baseline.state_store.save(state)
    result = spot.run_strategy_cycle([baseline, triple], Mock(), Mock(), watch=True, latched=False)
    assert result == "MARKET_HALTED"
    baseline.run_once.assert_not_called()
    triple.run_once.assert_not_called()
    assert baseline.state_store.load() == state


def test_pidfd_python_backend_uses_descriptor(monkeypatch: pytest.MonkeyPatch) -> None:
    opener, sender = Mock(return_value=10), Mock()
    monkeypatch.setattr(os, "pidfd_open", opener, raising=False)
    monkeypatch.setattr(signal, "pidfd_send_signal", sender, raising=False)
    backend = pidfd.backend()
    assert backend.name == "PYTHON"
    assert backend.open(123, 0) == 10
    backend.send(10, 0)
    opener.assert_called_once_with(123, 0)
    sender.assert_called_once_with(10, 0)


def test_missing_python_api_only_allows_verified_native_android(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "pidfd_open", None, raising=False)
    monkeypatch.setattr(signal, "pidfd_send_signal", None, raising=False)
    monkeypatch.setattr(pidfd, "native_android", lambda: False)
    fallback = Mock()
    monkeypatch.setattr(pidfd, "libc_backend", fallback)
    with pytest.raises(NotImplementedError):
        pidfd.backend()
    fallback.assert_not_called()
    monkeypatch.setattr(pidfd, "native_android", lambda: True)
    fallback.return_value = pidfd.Backend("ANDROID_LIBC", Mock(), Mock())
    assert pidfd.backend().name == "ANDROID_LIBC"


def test_pidfd_probe_current_process_only() -> None:
    # Linux CI must not silently skip a broken subprocess probe on a supported kernel.
    if callable(getattr(os, "pidfd_open", None)) and callable(getattr(signal, "pidfd_send_signal", None)):
        try:
            fd = os.pidfd_open(os.getpid(), 0)
            try:
                signal.pidfd_send_signal(fd, 0)
            finally:
                os.close(fd)
        except OSError:
            pytest.skip("Kernel denies PIDFD signal-zero self-test")
        result = pidfd.probe()
        assert result["status"] == "PASS" and result["backend"] == "PYTHON"
    else:
        result = pidfd.probe()
        if result["status"] != "PASS":
            pytest.skip("PIDFD unavailable in current interpreter; explicit device probe remains required")
        assert result["backend"] in ("ANDROID_LIBC", "ANDROID_ARM64_SYSCALL")


def test_pidfd_probe_rejects_terminated_child(monkeypatch: pytest.MonkeyPatch) -> None:
    result = Mock(returncode=-31, stdout="")
    monkeypatch.setattr(pidfd.subprocess, "run", Mock(return_value=result))
    report = pidfd.probe()
    assert report["status"] == "UNVERIFIED"
    assert report["child_returncode"] == -31


def test_android_libc_backend_signature_and_error(monkeypatch: pytest.MonkeyPatch) -> None:
    opener, sender = Mock(return_value=12), Mock(return_value=0)
    monkeypatch.setattr(pidfd.ctypes, "CDLL", lambda *args, **kwargs: SimpleNamespace(
        pidfd_open=opener, pidfd_send_signal=sender,
    ))
    backend = pidfd.libc_backend()
    assert backend.name == "ANDROID_LIBC"
    assert backend.open(123, 0) == 12
    backend.send(12, 0)
    opener.assert_called_once_with(123, 0)
    sender.assert_called_once_with(12, 0, None, 0)
    ctypes.set_errno(errno.EPERM)
    sender.return_value = -1
    with pytest.raises(OSError) as exc:
        backend.send(12, 0)
    assert exc.value.errno == errno.EPERM


def test_arm64_raw_backend_uses_only_fixed_pidfd_syscalls(monkeypatch: pytest.MonkeyPatch) -> None:
    syscall = Mock(side_effect=[13, 0])
    monkeypatch.setattr(pidfd.ctypes, "CDLL", lambda *args, **kwargs: SimpleNamespace(syscall=syscall))
    monkeypatch.setattr(pidfd.platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(pidfd.ctypes, "sizeof", lambda arg: 8)
    backend = pidfd.libc_backend()
    assert backend.name == "ANDROID_ARM64_SYSCALL"
    assert backend.open(123, 0) == 13
    backend.send(13, 0)
    calls = syscall.call_args_list
    assert [arg.value for arg in calls[0].args] == [434, 123, 0]
    assert [arg.value for arg in calls[1].args] == [424, 13, 0, None, 0]
    monkeypatch.setattr(pidfd.platform, "machine", lambda: "unknown")
    with pytest.raises(NotImplementedError):
        pidfd.libc_backend()
