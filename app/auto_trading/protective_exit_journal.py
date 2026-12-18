"""Durable offline protective lifecycle; no exchange transport or live authorization."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from app.auto_trading.maintenance import MaintenanceGate
from app.auto_trading.offline_handoff import atomic_json, lifecycle_lock, read_private_json
from app.auto_trading.protective_exit_lifecycle import Leg, Stage, new_legs

RECORD = "protective-journal.json"


@dataclass(frozen=True)
class Intent:
    account_binding: str
    entry_id: str
    generation: int
    quantity: Decimal
    sl: Leg
    tp: Leg
    payloads: tuple[tuple[tuple[str, str], ...], ...] = ()


def payload_digest(intent: Intent) -> str:
    data = [intent.account_binding, intent.entry_id, intent.generation, str(intent.quantity), intent.payloads]
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()


def validate_payloads(intent: Intent) -> None:
    if not intent.payloads:
        return
    if len(intent.payloads) != 2:
        raise ValueError("two payloads required")
    levels = []
    for pairs, leg, kind in zip(intent.payloads, (intent.sl, intent.tp), (
        "STOP_MARKET", "TAKE_PROFIT_MARKET",
    ), strict=True):
        row = dict(pairs)
        expected = {
            "symbol": "BTCUSDT", "side": "BUY", "positionSide": "BOTH",
            "algoType": "CONDITIONAL", "type": kind, "workingType": "CONTRACT_PRICE",
            "closePosition": "true", "clientAlgoId": leg.client_id,
        }
        if len(pairs) != len(row) or set(row) != set(expected) | {"triggerPrice"}:
            raise ValueError("invalid payload fields")
        if any(row[k] != v for k, v in expected.items()):
            raise ValueError("invalid payload identity")
        level = Decimal(row["triggerPrice"])
        if not level.is_finite() or level <= 0:
            raise ValueError("invalid trigger")
        levels.append(level)
    if levels[0] <= levels[1]:
        raise ValueError("crossed triggers")


class Journal:
    """One immutable intent per private directory; never automatically replace it."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _save(self, intent: Intent) -> None:
        def encode(leg: Leg) -> dict[str, object]:
            return {
                "client_id": leg.client_id, "stage": leg.stage.value,
                "exchange_id": leg.exchange_id, "filled": str(leg.filled),
            }

        row = {
            "schema_version": 1, "account_binding": intent.account_binding,
            "entry_id": intent.entry_id, "generation": intent.generation,
            "quantity": str(intent.quantity), "sl": encode(intent.sl), "tp": encode(intent.tp),
        }
        if intent.payloads:
            row.update(schema_version=2, payloads=intent.payloads, payload_hash=payload_digest(intent))
        atomic_json(self.directory, RECORD, row)

    def _load(self, account_binding: str, entry_id: str, generation: int) -> Intent:
        row = read_private_json(self.directory, RECORD)
        if (
            type(row.get("schema_version")) is not int or row["schema_version"] not in (1, 2)
            or row.get("account_binding") != account_binding or row.get("entry_id") != entry_id
            or type(row.get("generation")) is not int or row["generation"] != generation
        ):
            raise ValueError("journal identity mismatch")
        quantity = Decimal(row["quantity"])
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError("invalid quantity")

        def decode(name: str, expected: Leg) -> Leg:
            raw = row[name]
            stage = Stage(raw["stage"])
            filled = Decimal(raw["filled"])
            exchange_id = raw["exchange_id"]
            observed = stage in {Stage.ACTIVE, Stage.TERMINAL}
            if (
                raw["client_id"] != expected.client_id or not filled.is_finite()
                or not 0 <= filled <= quantity
                or (observed and (not isinstance(exchange_id, str) or not exchange_id))
                or (not observed and (exchange_id is not None or filled != 0))
            ):
                raise ValueError("invalid leg")
            return Leg(expected.client_id, stage, exchange_id, filled)

        sl, tp = new_legs(account_binding, entry_id, generation)
        sl, tp = decode("sl", sl), decode("tp", tp)
        if sl.filled + tp.filled > quantity or (
            sl.exchange_id is not None and sl.exchange_id == tp.exchange_id
        ):
            raise ValueError("inconsistent legs")
        intent = Intent(account_binding, entry_id, generation, quantity, sl, tp)
        if row["schema_version"] == 2:
            payloads = tuple(tuple(tuple(pair) for pair in leg) for leg in row["payloads"])
            intent = replace(intent, payloads=payloads)
            if not payloads or row["payload_hash"] != payload_digest(intent):
                raise ValueError("payload hash mismatch")
            validate_payloads(intent)
        elif "payloads" in row or "payload_hash" in row:
            raise ValueError("unexpected legacy payload")
        return intent

    def prepare(
        self, account_binding: str, entry_id: str, generation: int, quantity: Decimal, *,
        payloads: tuple[tuple[tuple[str, str], ...], ...] = (),
    ) -> Intent:
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError("invalid quantity")
        if not all(isinstance(x, str) and 0 < len(x) <= 128 for x in (account_binding, entry_id)):
            raise ValueError("invalid identity")
        sl, tp = new_legs(account_binding, entry_id, generation)
        intent = Intent(account_binding, entry_id, generation, quantity, sl, tp, payloads)
        validate_payloads(intent)
        # Bootstrap only the private lock, not the trading maintenance mode.
        with MaintenanceGate(self.directory)._lock(initialize=True):
            pass
        with lifecycle_lock(self.directory):
            try:
                (self.directory / RECORD).lstat()
            except FileNotFoundError:
                self._save(intent)
            else:
                raise ValueError("journal already exists")
        return intent

    def begin(self, account_binding: str, entry_id: str, generation: int, leg: str) -> Intent:
        """Record simulated submission before any hypothetical transport call."""
        if leg not in {"sl", "tp"}:
            raise ValueError("invalid leg")
        with lifecycle_lock(self.directory):
            intent = self._load(account_binding, entry_id, generation)
            if any(x.stage in {Stage.SUBMITTING, Stage.UNKNOWN, Stage.TERMINAL} for x in (
                intent.sl, intent.tp,
            )):
                raise ValueError("unresolved or terminal lifecycle")
            if intent.sl.filled or intent.tp.filled:
                raise ValueError("fill already observed")
            intent = replace(intent, **{leg: getattr(intent, leg).begin()})
            self._save(intent)
            return intent

    def recover(self, account_binding: str, entry_id: str, generation: int) -> Intent:
        """Never infer that a crashed submission did not reach an exchange."""
        with lifecycle_lock(self.directory):
            intent = self._load(account_binding, entry_id, generation)
            updated = replace(
                intent,
                sl=intent.sl.ambiguous() if intent.sl.stage == Stage.SUBMITTING else intent.sl,
                tp=intent.tp.ambiguous() if intent.tp.stage == Stage.SUBMITTING else intent.tp,
            )
            if updated != intent:
                self._save(updated)
            return updated

    def observe(
        self, account_binding: str, entry_id: str, generation: int, leg: str, *,
        client_id: str, exchange_id: str, terminal: bool, filled: Decimal,
    ) -> Intent:
        """Persist normalized simulated evidence; caller is not a trusted exchange."""
        if leg not in {"sl", "tp"} or type(terminal) is not bool or len(exchange_id) > 128:
            raise ValueError("invalid observation")
        with lifecycle_lock(self.directory):
            intent = self._load(account_binding, entry_id, generation)
            updated = getattr(intent, leg).observe(
                client_id=client_id, exchange_id=exchange_id, terminal=terminal, filled=filled,
            )
            sibling = intent.tp if leg == "sl" else intent.sl
            if updated.filled + sibling.filled > intent.quantity or exchange_id == sibling.exchange_id:
                raise ValueError("inconsistent observation")
            intent = replace(intent, **{leg: updated})
            self._save(intent)
            return intent
