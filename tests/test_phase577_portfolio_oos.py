"""Prospective time boundary, append-only journal and recovery regressions."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models import Candle, MarketRegime, TradeAction, TradeSignal
from app.research.candidate_v2 import POLICIES
from app.research.candidate_v2_research import CandidateV2Research
from app.research.execution_realism import ExecutionRealismConfig
from app.research.portfolio_forward import accumulate, first_eligible, freeze, replay_rows, stress_config
from app.research.portfolio_oos_ledger import (
    ACCOUNTS,
    HOUR_MS,
    SCHEMA,
    append_rows,
    connect,
    initialize,
    read_pin,
    read_rows,
    snapshot,
)
from app.research.portfolio_simulation import PortfolioConfig

START = 1_800_000_000_000


def pin() -> dict:
    cfg = ExecutionRealismConfig()
    return {
        "schema_version": SCHEMA, "first_eligible_ms": START,
        "frozen_at": datetime.fromtimestamp((START - 1) / 1000, tz=UTC).isoformat(),
        "policy": asdict(POLICIES[0]), "policy_hash": "test",
        "portfolio": asdict(PortfolioConfig()), "execution": asdict(cfg),
        "stress_execution": asdict(stress_config(cfg)),
    }


def candles(hours: int) -> list[Candle]:
    return [
        Candle(timestamp_ms=START + i * HOUR_MS, open=100, high=101, low=99, close=100, volume=1)
        for i in range(-300, hours)
    ]


def test_freeze_strictly_next_hour() -> None:
    now = datetime.fromtimestamp(START / 1000, tz=UTC)
    assert first_eligible(now) == START + HOUR_MS
    assert first_eligible(datetime.fromtimestamp((START - 1000) / 1000, tz=UTC)) == START


def test_replay_prefix_stable_and_no_warmup_evidence() -> None:
    first = replay_rows(candles(2), pin(), START + 2 * HOUR_MS)
    later = replay_rows(candles(4), pin(), START + 4 * HOUR_MS)
    assert first == later[:2]
    assert first[0]["hour_ms"] == START
    assert set(first[0]["accounts"]) == set(ACCOUNTS)
    assert all(account["trades"] == [] for row in later for account in row["accounts"].values())
    assert replay_rows(candles(1), pin(), START + HOUR_MS) == []


def test_ledger_append_restart_idempotent_and_source_revision(tmp_path: Path) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    initialize(path, pin())
    with pytest.raises(FileExistsError):
        initialize(path, pin())
    with closing(connect(path)) as db, db:
        frozen = read_pin(db)
        first = replay_rows(candles(2), frozen, START + 2 * HOUR_MS)
        assert append_rows(db, frozen, [], first) == 2
    with closing(connect(path)) as db, db:
        old = read_rows(db, read_pin(db))
        assert append_rows(db, pin(), old, first) == 0
        later = replay_rows(candles(4), pin(), START + 4 * HOUR_MS)
        assert append_rows(db, pin(), old, later) == 2
    revised = candles(5)
    revised[0] = revised[0].model_copy(update={"volume": 2})
    with closing(connect(path)) as db:
        with pytest.raises(ValueError, match="revision"), db:
            append_rows(db, pin(), read_rows(db, pin()), replay_rows(revised, pin(), START + 5 * HOUR_MS))
        assert len(read_rows(db, pin())) == 4
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("DELETE FROM evidence")
    status = snapshot(path, now=datetime.fromtimestamp((START + 4 * HOUR_MS) / 1000, tz=UTC))
    assert status["observed_hours"] == 4
    assert status["accounts"]["canonical"]["closed_trades"] == 0
    assert status["promotion_allowed"] is False


def test_missing_gap_and_invalid_ledger_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    assert snapshot(path)["operational_state"] == "MISSING"
    with pytest.raises(ValueError, match="existing"):
        connect(path)
    with pytest.raises(ValueError, match="missing"):
        replay_rows(candles(3)[1:], pin(), START + 3 * HOUR_MS)
    path.write_text("not a database")
    assert snapshot(path)["operational_state"] == "INVALID"


def manifest() -> dict:
    policy = POLICIES[1].to_dict()
    body = {
        "schema_version": CandidateV2Research.MANIFEST_SCHEMA_VERSION,
        "phase": "5.7.2", "research_only": True, "auto_production_promotion": False,
        "frozen_at": "2026-11-23T16:52:54+00:00",
        "discovery_cutoff": "2026-08-30T15:00:00+00:00",
        "selected_policy": policy, "selected_policy_hash": CandidateV2Research._hash(policy),
        "discovery_order_ids": ["hist-old-discovery-0"],
        "v1_oos_reuse_allowed": False, "oos_retuning_allowed": False,
    }
    return {**body, "manifest_hash": CandidateV2Research._hash(body)}


class Market:
    def __init__(self) -> None:
        self.calls = 0
        self.revised = False

    def fetch_range(self, symbol: str, timeframe: str, *, since_ms: int, until_ms: int) -> list[Candle]:
        self.calls += 1
        assert symbol == "BTC/USDT" and timeframe == "1h"
        assert since_ms == START - 300 * HOUR_MS
        result = candles((until_ms - START) // HOUR_MS)
        if self.revised:
            result[0] = result[0].model_copy(update={"volume": 2})
        return result


def at(hours: int) -> datetime:
    return datetime.fromtimestamp((START + hours * HOUR_MS) / 1000, tz=UTC)


def test_real_manifest_freeze_and_catchup(tmp_path: Path) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    m = manifest()
    market = Market()
    freeze(path, m, now=at(-1))
    assert accumulate(path, m, market, now=at(1)) == 0
    assert market.calls == 0
    assert accumulate(path, m, market, now=at(2)) == 2
    assert accumulate(path, m, market, now=at(2)) == 0
    assert market.calls == 1
    assert accumulate(path, m, market, now=at(5)) == 3
    market.revised = True
    with pytest.raises(ValueError, match="revision"):
        accumulate(path, m, market, now=at(6))
    with closing(connect(path, readonly=True)) as db:
        assert len(read_rows(db, read_pin(db))) == 5
    calls = market.calls
    m["selected_policy"]["max_long_rsi"] = 999
    with pytest.raises(ValueError):
        accumulate(path, m, market, now=at(7))
    assert market.calls == calls


class EntryStub:
    strategy_id = "stub"
    min_candles = 2

    def analyze(self, bars: list[Candle], symbol: str, timeframe: str) -> TradeSignal:
        return TradeSignal(
            symbol=symbol, timeframe=timeframe,
            action=TradeAction.BUY if len(bars) <= 301 else TradeAction.HOLD,
            confidence=1, regime=MarketRegime.BULL_TREND,
            entry_price=100, stop_loss=95, take_profit=110,
        )


def test_first_eligible_decision_and_closed_trade_replay(monkeypatch) -> None:
    monkeypatch.setattr("app.research.portfolio_forward.canonical_replay_strategies", lambda: (EntryStub(),))
    bars = candles(3)
    bars[301] = bars[301].model_copy(update={"low": 94})
    first = replay_rows(bars[:302], pin(), START + 2 * HOUR_MS)
    extended = replay_rows(bars, pin(), START + 3 * HOUR_MS)
    assert extended[:2] == first
    assert first[0]["accounts"]["canonical"]["trades"] == []
    trade = first[1]["accounts"]["canonical"]["trades"][0]
    assert trade["opened_at_ms"] == START + HOUR_MS
    assert trade["exit_reason"] == "STOP_INTRABAR"
    assert trade["net_realized_pnl"] < 0


def test_initialize_without_hard_link_support(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delattr(os, "link", raising=False)
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    initialize(path, pin())
    original = path.read_bytes()
    with closing(connect(path, readonly=True)) as db:
        assert read_pin(db) == pin()
        assert read_rows(db, pin()) == []
    with pytest.raises(FileExistsError, match="do not refreeze"):
        initialize(path, {**pin(), "policy_hash": "different"})
    assert path.read_bytes() == original


def test_initialize_exclusive_reservation_preserves_racing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    original_open = os.open

    def racing_open(name: Path, flags: int, mode: int = 0o777) -> int:
        assert name == path
        assert flags & os.O_EXCL
        path.write_bytes(b"existing evidence")
        return original_open(name, flags, mode)

    monkeypatch.setattr(os, "open", racing_open)
    with pytest.raises(FileExistsError, match="do not refreeze"):
        initialize(path, pin())
    assert path.read_bytes() == b"existing evidence"


def test_failed_initialization_stays_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"

    def fail_connect(_path: Path) -> sqlite3.Connection:
        raise sqlite3.OperationalError("simulated interruption before schema commit")

    with monkeypatch.context() as patch:
        patch.setattr("app.research.portfolio_oos_ledger.connect", fail_connect)
        with pytest.raises(sqlite3.OperationalError, match="interruption"):
            initialize(path, pin())
    assert path.is_file()
    assert snapshot(path)["operational_state"] == "INVALID"
    with pytest.raises(FileExistsError, match="do not refreeze"):
        initialize(path, pin())
