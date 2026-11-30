"""Causal reference comparison and locked-by-default observation regressions."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models import Candle, MarketRegime, TradeAction, TradeSignal
from app.research.candidate_v2 import POLICIES
from app.research.portfolio_forward import code_pin
from app.research.portfolio_oos_ledger import HOUR_MS, SCHEMA, connect, digest, initialize
from app.research.promotion_observability import PromotionGateObservability
from app.research.research_operations import ResearchOperationsProjection
from app.research.shadow_engine import WINDOW, compare
from app.research.shadow_journal import NAME, REVIEW, authorize, collect, snapshot
from scripts.run_phase580_shadow import demo

START = 1_800_000_000_000


def at(hour: int) -> datetime:
    return datetime.fromtimestamp((START + hour * HOUR_MS) / 1000, tz=UTC)


def bars(until: int) -> list[Candle]:
    return [
        Candle(timestamp_ms=until - (WINDOW-i)*HOUR_MS, open=100, close=100,
               high=101, low=99, volume=1)
        for i in range(WINDOW)
    ]


class Stub:
    strategy_id = "test_long"
    min_candles = 201

    def analyze(self, candles: list[Candle], symbol: str, timeframe: str) -> TradeSignal:
        return TradeSignal(
            symbol=symbol, timeframe=timeframe, action=TradeAction.BUY,
            confidence=1, regime=MarketRegime.BULL_TREND,
            entry_price=100, stop_loss=95, take_profit=110,
        )


class Market:
    calls = 0

    def fetch_range(self, symbol: str, timeframe: str, *, since_ms: int, until_ms: int) -> list[Candle]:
        assert symbol == "BTC/USDT" and timeframe == "1h"
        assert since_ms == until_ms - WINDOW * HOUR_MS
        self.calls += 1
        return bars(until_ms)


def test_demo_and_causal_window() -> None:
    report = demo()
    assert report["mode"] == "SYNTHETIC_OFFLINE_DEMO_NOT_EVIDENCE"
    assert len(report["comparisons"]) == 2
    assert report["trade_execution"] is False
    with pytest.raises(ValueError, match="chronological"):
        compare(bars(START + HOUR_MS), POLICIES[1], closed_until_ms=START)
    with pytest.raises(ValueError, match="chronological"):
        compare(bars(START)[1:], POLICIES[1], closed_until_ms=START)


def test_reference_filter_and_indicative_risk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.research.shadow_engine.canonical_replay_strategies", lambda: (Stub(),))
    report = compare(bars(START), POLICIES[1], closed_until_ms=START)
    row = report["comparisons"][0]
    assert row["reference"]["action"] == "BUY"
    assert row["candidate"]["action"] == "HOLD"
    assert row["filtered_entry"] and row["indicative_risk"] is None
    monkeypatch.setattr("app.research.candidate_v2.EntryQualityPolicy.passes", lambda *a, **kw: True)
    row = compare(bars(START), POLICIES[1], closed_until_ms=START)["comparisons"][0]
    assert row["agreement"] and row["indicative_risk"]["approved"]
    assert row["indicative_risk"]["quantity"] == pytest.approx(10)
    assert row["indicative_risk"]["max_loss"] == pytest.approx(50)


def test_locked_no_market_access_or_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    monkeypatch.setattr("app.research.shadow_journal.gate_snapshot", lambda *a, **kw: {"state": "WAITING"})
    market = Market()
    assert snapshot(path)["state"] == "LOCKED"
    with pytest.raises(PermissionError):
        authorize(path, REVIEW)
    with pytest.raises(PermissionError):
        collect(path, market)
    assert market.calls == 0
    assert not path.with_name(NAME).exists()


def test_authorized_journal_no_backfill_and_gate_revocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    pin = {"schema_version": SCHEMA, "policy": POLICIES[1].to_dict(), "code_pin": code_pin()}
    initialize(path, pin)
    original = path.read_bytes()
    gate = {
        "state": "ELIGIBLE_FOR_SHADOW_REVIEW", "shadow_review_eligible": True,
        "promotion_allowed": False, "trade_execution": False, "research_only": True,
        "experiment_hash": digest(pin), "registration_hash": "test",
    }
    monkeypatch.setattr("app.research.shadow_journal.gate_snapshot", lambda *a, **kw: gate)
    with pytest.raises(PermissionError):
        authorize(path, "")
    auth = authorize(path, REVIEW, now=at(0))
    assert auth["first_candle_open_ms"] == START + HOUR_MS
    with pytest.raises(FileExistsError):
        authorize(path, REVIEW, now=at(0))
    market = Market()
    assert collect(path, market, now=at(1)) == 0
    assert collect(path, market, now=at(2)) == 1
    assert collect(path, market, now=at(2)) == 0
    assert collect(path, market, now=at(5)) == 1
    result = snapshot(path, now=at(5))
    assert result["observed_hours"] == 2 and result["missing_hours"] == 2
    assert result["decisions"] == 4 and result["trade_execution"] is False
    assert market.calls == 2
    assert path.read_bytes() == original
    with closing(connect(path.with_name(NAME))) as db:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("DELETE FROM decisions")
    gate["state"] = "BLOCKED"
    with pytest.raises(PermissionError):
        collect(path, market, now=at(6))
    assert market.calls == 2
    assert snapshot(path, now=at(6))["state"] == "LOCKED"


def test_operations_exposes_locked_shadow_without_creating_state(tmp_path: Path) -> None:
    ledger = tmp_path / "phase577_portfolio_oos.sqlite3"
    report = ResearchOperationsProjection(
        promotion_observability=PromotionGateObservability(tmp_path / "promotion.json"),
        integrity_report_path=tmp_path / "integrity.json",
        checkpoint_path=tmp_path / "checkpoint.json",
        scheduler_state_path=tmp_path / "scheduler.json",
        portfolio_oos_path=ledger,
    ).snapshot()
    assert report["shadow_trading"]["state"] == "LOCKED"
    assert report["shadow_trading"]["trade_execution"] is False
    assert report["portfolio_promotion_gate"]["state"] == "BLOCKED"
    assert not ledger.with_name(NAME).exists()
