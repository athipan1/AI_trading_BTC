"""Prospective time boundary, append-only journal and recovery regressions."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.models import Candle
from app.research.candidate_v2 import POLICIES
from app.research.execution_realism import ExecutionRealismConfig
from app.research.portfolio_forward import first_eligible, replay_rows, stress_config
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
