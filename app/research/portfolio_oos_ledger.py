"""Phase 5.7.7 transactional, append-only research evidence (not broker state)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HOUR_MS = 3_600_000
MAX_HOURS = 5000
SCHEMA = "phase577_portfolio_oos_v1"
ACCOUNTS = ("canonical", "candidate_v2", "canonical_stress", "candidate_v2_stress")


def digest(value: Any) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def encode(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def connect(path: Path, *, readonly: bool = False) -> sqlite3.Connection:
    if path.is_symlink() or not path.is_file():
        raise ValueError("existing Phase 5.7.7 ledger required; never recreate implicitly")
    mode = "ro" if readonly else "rw"
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=5)


def initialize(path: Path, pin: dict[str, Any]) -> None:
    if path.exists() or path.is_symlink():
        raise FileExistsError("Phase 5.7.7 already initialized; do not refreeze")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Android/Termux Python may not expose os.link. Reserve the final name
    # atomically, with no overwrite even if two initializers race.
    payload = encode(pin)
    fingerprint = digest(pin)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise FileExistsError("Phase 5.7.7 already initialized; do not refreeze") from exc
    os.close(descriptor)
    # All schema, pin and triggers are committed together. A process death
    # before commit leaves a reserved invalid ledger, never a second freeze.
    # Preserve that file for explicit investigation; do not unlink on errors.
    with closing(connect(path)) as db, db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE experiment (id INTEGER PRIMARY KEY CHECK(id=1),
                payload TEXT NOT NULL, hash TEXT NOT NULL);
            CREATE TABLE evidence (hour_ms INTEGER PRIMARY KEY, payload TEXT NOT NULL,
                hash TEXT NOT NULL);
            CREATE TABLE heartbeat (id INTEGER PRIMARY KEY CHECK(id=1),
                observed_at TEXT NOT NULL, result TEXT NOT NULL);
        """)
        db.execute("INSERT INTO experiment VALUES (1, ?, ?)", (payload, fingerprint))
        for table in ("experiment", "evidence"):
            for action in ("UPDATE", "DELETE"):
                db.execute(
                    f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable evidence'); END"
                )


def read_pin(db: sqlite3.Connection) -> dict[str, Any]:
    row = db.execute("SELECT payload, hash FROM experiment WHERE id=1").fetchone()
    if row is None:
        raise ValueError("missing frozen experiment")
    pin = json.loads(row[0])
    if pin.get("schema_version") != SCHEMA or digest(pin) != row[1]:
        raise ValueError("invalid frozen experiment hash")
    return pin


def read_rows(db: sqlite3.Connection, pin: dict[str, Any]) -> list[dict[str, Any]]:
    previous = digest(pin)
    expected = pin["first_eligible_ms"]
    result = []
    for timestamp, raw, fingerprint in db.execute(
        "SELECT hour_ms, payload, hash FROM evidence ORDER BY hour_ms"
    ):
        row = json.loads(raw)
        if timestamp != expected or row.get("hour_ms") != timestamp:
            raise ValueError("evidence gap or foreign timestamp")
        if row.get("previous_hash") != previous or digest(row) != fingerprint:
            raise ValueError("evidence hash-chain mismatch")
        if set(row["accounts"]) != set(ACCOUNTS):
            raise ValueError("foreign portfolio account")
        result.append(row)
        expected += HOUR_MS
        previous = fingerprint
    if len(result) > MAX_HOURS:
        raise ValueError("evidence exceeds frozen study horizon")
    return result


def append_rows(
    db: sqlite3.Connection, pin: dict[str, Any], old: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> int:
    if len(incoming) > MAX_HOURS or len(incoming) < len(old):
        raise ValueError("replay horizon mismatch")
    previous = digest(pin)
    for index, item in enumerate(incoming):
        row = {**item, "previous_hash": previous}
        expected = pin["first_eligible_ms"] + index * HOUR_MS
        if row["hour_ms"] != expected or set(row["accounts"]) != set(ACCOUNTS):
            raise ValueError("invalid replay evidence")
        fingerprint = digest(row)
        if index < len(old):
            if row != old[index] or fingerprint != digest(old[index]):
                raise ValueError("historical source/replay revision: no evidence committed")
        else:
            db.execute(
                "INSERT INTO evidence VALUES (?, ?, ?)",
                (expected, encode(row), fingerprint),
            )
        previous = fingerprint
    return len(incoming) - len(old)


def heartbeat(db: sqlite3.Connection, result: str) -> None:
    db.execute(
        "INSERT INTO heartbeat VALUES (1, ?, ?) ON CONFLICT(id) DO UPDATE SET "
        "observed_at=excluded.observed_at, result=excluded.result",
        (datetime.now(UTC).isoformat(), result),
    )


def snapshot(path: Path, *, now: datetime | None = None) -> dict[str, Any]:
    """Read-only UI projection. Missing/invalid/stale data never means zero trades."""
    base: dict[str, Any] = {
        "phase": "5.7.7", "research_only": True, "promotion_allowed": False,
        "trade_execution": False, "operational_state": "MISSING",
    }
    if not path.exists():
        return base
    current = now or datetime.now(UTC)
    try:
        with closing(connect(path, readonly=True)) as db:
            db.execute("BEGIN")
            pin = read_pin(db)
            rows = read_rows(db, pin)
            beat = db.execute("SELECT observed_at, result FROM heartbeat WHERE id=1").fetchone()
        accounts: dict[str, Any] = {}
        for name in ACCOUNTS:
            if not rows:
                accounts[name] = {"equity_usdt": None, "closed_trades": None}
                continue
            last = rows[-1]["accounts"][name]
            accounts[name] = {
                "equity_usdt": last["equity_usdt"],
                "return_fraction": last["equity_usdt"] / pin["portfolio"]["initial_capital"] - 1,
                "max_sampled_drawdown": max(
                    row["accounts"][name]["max_sampled_drawdown"] for row in rows
                ),
                "closed_trades": sum(len(row["accounts"][name]["trades"]) for row in rows),
                "open_positions": last["open_positions"],
                "circuit_breaker_latched": last["halted"],
                "equity_history": [
                    {"hour_ms": row["hour_ms"], "equity_usdt": row["accounts"][name]["equity_usdt"]}
                    for row in rows[-168:]
                ],
            }
        state = "WAITING"
        observed_at = beat[0] if beat else None
        if beat:
            age = (current - datetime.fromisoformat(beat[0])).total_seconds()
            if age < -120:
                state = "INVALID"
            elif age > 900:
                state = "STALE"
            elif beat[1] != "SUCCESS":
                state = "ERROR"
            elif rows:
                state = "HEALTHY"
        elif (current - datetime.fromisoformat(pin["frozen_at"])).total_seconds() > 900:
            state = "STALE"
        latest_until = rows[-1]["hour_ms"] + HOUR_MS if rows else None
        if len(rows) == MAX_HOURS and state == "HEALTHY":
            state = "HORIZON_COMPLETE"
        elif state == "HEALTHY" and current.timestamp() * 1000 - latest_until > 2 * HOUR_MS:
            state = "STALE"
        return {
            **base, "operational_state": state, "frozen_at": pin["frozen_at"],
            "experiment_hash": digest(pin), "policy_hash": pin["policy_hash"],
            "first_eligible_ms": pin["first_eligible_ms"], "observed_at": observed_at,
            "last_processed_until_ms": latest_until, "observed_hours": len(rows),
            "accounts": accounts,
        }
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError):
        return {**base, "operational_state": "INVALID"}
