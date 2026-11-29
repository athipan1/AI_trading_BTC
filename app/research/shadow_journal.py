"""Independent Phase 5.8.0 journal; official collection requires explicit human review."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.research.binance_public_ohlcv import BinancePublicOHLCV
from app.research.candidate_v2 import EntryQualityPolicy
from app.research.portfolio_forward import code_pin
from app.research.portfolio_oos_ledger import HOUR_MS, connect, digest, encode, read_pin
from app.research.portfolio_promotion_gate import snapshot as gate_snapshot
from app.research.shadow_engine import WINDOW, compare

NAME = "phase580_shadow_journal.sqlite3"
SCHEMA = "phase580_shadow_v1"
REVIEW = "AUTHORIZE_SHADOW_OBSERVATION_ONLY"


def _ms(now: datetime) -> int:
    if now.tzinfo is None:
        raise ValueError("timezone-aware clock required")
    return int(now.timestamp() * 1000)


def _code() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    paths = (
        "app/research/shadow_engine.py", "app/research/shadow_journal.py",
        "app/risk/engine.py", "app/research/portfolio_promotion_gate.py",
        "scripts/run_phase580_shadow.py",
    )
    return {
        "upstream": code_pin(),
        "sources": {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths},
    }


def _gate_ok(gate: dict[str, Any]) -> bool:
    return (
        gate.get("state") == "ELIGIBLE_FOR_SHADOW_REVIEW"
        and gate.get("shadow_review_eligible") is True
        and gate.get("promotion_allowed") is False
        and gate.get("trade_execution") is False
        and gate.get("research_only") is True
        and bool(gate.get("registration_hash"))
        and bool(gate.get("experiment_hash"))
    )


def authorize(ledger: Path, acknowledgement: str, *, now: datetime | None = None) -> dict[str, Any]:
    current = now or datetime.now(UTC)
    timestamp = _ms(current)
    if acknowledgement != REVIEW:
        raise PermissionError("explicit human shadow-only authorization required")
    gate = gate_snapshot(ledger, now=current)
    if not _gate_ok(gate):
        raise PermissionError("Phase 5.7.8 has not qualified for shadow review")
    with closing(connect(ledger, readonly=True)) as db:
        pin = read_pin(db)
    if digest(pin) != gate["experiment_hash"] or pin["code_pin"] != code_pin():
        raise ValueError("experiment or runtime pin mismatch")
    record = {
        "schema": SCHEMA, "authorized_at_ms": timestamp,
        "first_candle_open_ms": (timestamp // HOUR_MS + 1) * HOUR_MS,
        "experiment_hash": gate["experiment_hash"], "registration_hash": gate["registration_hash"],
        "gate_hash": digest(gate), "policy": pin["policy"], "code": _code(),
        "research_only": True, "trade_execution": False, "promotion_allowed": False,
    }
    path = ledger.with_name(NAME)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    # No replacement or implicit reset. An interrupted initialization is invalid.
    with closing(connect(path)) as db, db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE authorization (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT, hash TEXT);
            CREATE TABLE decisions (hour_ms INTEGER PRIMARY KEY, payload TEXT, hash TEXT);
        """)
        db.execute("INSERT INTO authorization VALUES (1, ?, ?)", (encode(record), digest(record)))
        for table in ("authorization", "decisions"):
            for action in ("UPDATE", "DELETE"):
                db.execute(
                    f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable shadow journal'); END"
                )
    return record


def _read(db: sqlite3.Connection) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    stored = db.execute("SELECT payload, hash FROM authorization WHERE id=1").fetchone()
    if stored is None:
        raise ValueError("missing shadow authorization")
    raw, checksum = stored
    auth = json.loads(raw)
    first = auth["first_candle_open_ms"]
    if (
        digest(auth) != checksum or auth["schema"] != SCHEMA or auth["code"] != _code()
        or first != (auth["authorized_at_ms"] // HOUR_MS + 1) * HOUR_MS
        or auth["trade_execution"] is not False or auth["promotion_allowed"] is not False
        or auth["research_only"] is not True
    ):
        raise ValueError("invalid authorization or changed code")
    rows = []
    previous = checksum
    last = first - HOUR_MS
    for hour, payload, fingerprint in db.execute(
        "SELECT hour_ms, payload, hash FROM decisions ORDER BY hour_ms"
    ):
        row = json.loads(payload)
        if (
            digest(row) != fingerprint or row["previous_hash"] != previous
            or hour != row["candle_open_ms"] or hour % HOUR_MS or hour <= last
            or row["closed_until_ms"] != hour + HOUR_MS
            or not hour + HOUR_MS <= row["recorded_at_ms"] < hour + 2 * HOUR_MS
            or row["policy_hash"] != digest(auth["policy"])
            or row["research_only"] is not True
            or row["trade_execution"] is not False or row["promotion_allowed"] is not False
        ):
            raise ValueError("invalid shadow journal chain or decision timestamp")
        rows.append(row)
        previous, last = fingerprint, hour
    return auth, rows


def _matches(auth: dict[str, Any], gate: dict[str, Any]) -> bool:
    return _gate_ok(gate) and auth["gate_hash"] == digest(gate)


def collect(ledger: Path, market: BinancePublicOHLCV, *, now: datetime | None = None) -> int:
    current = now or datetime.now(UTC)
    timestamp = _ms(current)
    gate = gate_snapshot(ledger, now=current)
    if not _gate_ok(gate):
        raise PermissionError("shadow runtime locked by Phase 5.7.8")
    with closing(connect(ledger.with_name(NAME))) as db, db:
        db.execute("BEGIN IMMEDIATE")
        auth, rows = _read(db)
        if not _matches(auth, gate):
            raise PermissionError("shadow review authorization does not match gate")
        until = timestamp // HOUR_MS * HOUR_MS
        hour = until - HOUR_MS
        if hour < auth["first_candle_open_ms"]:
            return 0
        if rows and hour < rows[-1]["candle_open_ms"]:
            raise ValueError("clock moved behind journal")
        if rows and hour == rows[-1]["candle_open_ms"]:
            return 0
        candles = market.fetch_range("BTC/USDT", "1h", since_ms=until - WINDOW * HOUR_MS, until_ms=until)
        row = compare(candles, EntryQualityPolicy(**auth["policy"]), closed_until_ms=until)
        recorded = _ms(now or datetime.now(UTC))
        if not timestamp <= recorded < until + HOUR_MS:
            raise ValueError("decision missed observation hour; never backfill as live")
        # Check eligibility again before committing the observation.
        if not _matches(auth, gate_snapshot(ledger, now=now or datetime.now(UTC))):
            raise PermissionError("gate changed during observation")
        row.update(recorded_at_ms=recorded, previous_hash=digest(rows[-1]) if rows else digest(auth))
        db.execute("INSERT INTO decisions VALUES (?, ?, ?)", (hour, encode(row), digest(row)))
        return 1


def snapshot(ledger: Path, *, gate: dict[str, Any] | None = None,
             now: datetime | None = None) -> dict[str, Any]:
    current = now or datetime.now(UTC)
    gate = gate if gate is not None else gate_snapshot(ledger, now=current)
    base: dict[str, Any] = {
        "phase": "5.8.0", "schema_version": SCHEMA, "state": "LOCKED",
        "gate_state": gate.get("state"), "research_only": True,
        "trade_execution": False, "promotion_allowed": False,
        "basis": "CANONICAL_REFERENCE_SIGNAL_NOT_PRODUCTION_ORDER",
    }
    path = ledger.with_name(NAME)
    if not _gate_ok(gate):
        return {**base, "reason": "PORTFOLIO_GATE_NOT_ELIGIBLE"}
    if not path.exists():
        return {**base, "reason": "HUMAN_AUTHORIZATION_REQUIRED"}
    try:
        with closing(connect(path, readonly=True)) as db:
            db.execute("BEGIN")
            auth, rows = _read(db)
        if not _matches(auth, gate) or auth["authorized_at_ms"] > _ms(current):
            raise ValueError("authorization mismatch")
        latest = _ms(current) // HOUR_MS * HOUR_MS - HOUR_MS
        if rows and (rows[-1]["candle_open_ms"] > latest or rows[-1]["recorded_at_ms"] > _ms(current)):
            raise ValueError("future decision")
        expected = max(0, (latest - auth["first_candle_open_ms"]) // HOUR_MS + 1)
        signals = [item for row in rows for item in row["comparisons"]]
        entries = [item for item in signals if item["reference_entry"]]
        accepted = sum(not item["filtered_entry"] for item in entries)
        state = "WAITING" if expected == 0 else "OBSERVED" if (
            rows and rows[-1]["candle_open_ms"] == latest
        ) else "STALE"
        return {
            **base, "state": state, "reason": None,
            "observed_hours": len(rows), "missing_hours": expected - len(rows),
            "decisions": len(signals), "reference_entries": len(entries),
            "accepted_entries": accepted, "filtered_entries": len(entries) - accepted,
            "entry_acceptance_fraction": accepted / len(entries) if entries else None,
            "latest": rows[-1] if rows else None,
            "authorization_hash": digest(auth),
        }
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return {**base, "state": "INVALID", "reason": "JOURNAL_OR_AUTHORIZATION_INVALID"}
