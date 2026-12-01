"""Operator-owned approval ledger. Only a fixed, non-trading memory action is executable."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from app.integrations.hermes_agent.secure_policy import (
    ACTION,
    MEMORY_SCHEMA,
    canonical,
    digest,
    fresh,
    observation,
    private_root,
    validate_digest,
)
from app.integrations.hermes_agent.snapshot import read_snapshot

TTL_SECONDS = 300


class ApprovalLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.uid = os.getuid()
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS requests (
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload TEXT NOT NULL,
                    created REAL NOT NULL, expires REAL NOT NULL, owner INTEGER NOT NULL,
                    state TEXT NOT NULL, decided REAL
                );
                CREATE TABLE IF NOT EXISTS memory (
                    digest TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                    payload TEXT NOT NULL, approved REAL NOT NULL, owner INTEGER NOT NULL
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def request(self, snapshot: Path, expected: str, *, now: datetime) -> dict[str, object]:
        validate_digest(expected)
        result = read_snapshot(snapshot, now=now)
        if result["status"] != "AVAILABLE":
            raise ValueError("fresh snapshot required")
        item = observation(result)
        if digest(item) != expected:
            raise ValueError("snapshot changed; request a new proposal")
        request_id = secrets.token_hex(16)
        timestamp = now.timestamp()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM memory WHERE digest=?", (expected,)).fetchone():
                raise ValueError("observation already approved")
            db.execute(
                "INSERT INTO requests VALUES (?, ?, ?, ?, ?, ?, 'PENDING', NULL)",
                (request_id, expected, canonical(item), timestamp, timestamp + TTL_SECONDS, self.uid),
            )
        return {"id": request_id, "action": ACTION, "digest": expected,
                "expires_at": timestamp + TTL_SECONDS, "state": "PENDING"}

    def inspect(self, request_id: str) -> dict[str, object]:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None or row["owner"] != self.uid:
            raise PermissionError("unknown request or wrong operator UID")
        return {"id": row["id"], "action": ACTION, "digest": row["digest"],
                "expires_at": row["expires"], "state": row["state"],
                "observation": observation(json.loads(row["payload"]))}

    def decide(self, request_id: str, *, approve: bool, now: datetime) -> str:
        timestamp = now.timestamp()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if row is None or row["owner"] != self.uid or row["state"] != "PENDING":
                raise PermissionError("request not pending for this operator")
            item = observation(json.loads(row["payload"]))
            if digest(item) != row["digest"]:
                raise ValueError("stored observation integrity failure")
            if timestamp < row["created"] or timestamp >= row["expires"] or not fresh(item, now):
                state = "EXPIRED"
            elif not approve:
                state = "DENIED"
            elif db.execute("SELECT 1 FROM memory WHERE digest=?", (row["digest"],)).fetchone():
                state = "DUPLICATE"
            else:
                db.execute(
                    "INSERT INTO memory VALUES (?, ?, ?, ?, ?)",
                    (row["digest"], request_id, row["payload"], timestamp, self.uid),
                )
                state = "APPROVED"
            db.execute("UPDATE requests SET state=?, decided=? WHERE id=?", (state, timestamp, request_id))
        return state

    def memory(self) -> dict[str, object]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT digest, payload FROM memory ORDER BY approved DESC, digest LIMIT 50"
            ).fetchall()
        items = []
        for row in rows:
            item = observation(json.loads(row["payload"]))
            if digest(item) != row["digest"]:
                raise ValueError("memory integrity failure")
            items.append({"digest": row["digest"], **item})
        return {"schema_version": MEMORY_SCHEMA, "items": items}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    request = subs.add_parser("request")
    request.add_argument("digest")
    for name in ("inspect", "approve", "deny"):
        subs.add_parser(name).add_argument("request_id")
    subs.add_parser("memory")
    args = parser.parse_args()
    # Local OS operator is the trust boundary; Discord text never authenticates approvals.
    if args.command in ("request", "approve", "deny") and not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Interactive operator terminal required", file=sys.stderr)
        return 1
    os.umask(0o077)
    try:
        root = private_root()
        ledger = ApprovalLedger(root / "approval.sqlite3")
        if args.command == "request":
            result = ledger.request(root / "research.json", args.digest, now=datetime.now(UTC))
        elif args.command == "inspect":
            result = ledger.inspect(args.request_id)
        elif args.command == "memory":
            result = ledger.memory()
        else:
            review = ledger.inspect(args.request_id)
            print(json.dumps(review, indent=2, ensure_ascii=False))
            phrase = f"{args.command.upper()} {args.request_id}"
            if input(f"Type {phrase}: ") != phrase:
                print("No decision recorded", file=sys.stderr)
                return 1
            result = {"state": ledger.decide(
                args.request_id, approve=args.command == "approve", now=datetime.now(UTC),
            )}
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, EOFError):
        print("Approval operation rejected; no trading authority granted", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
