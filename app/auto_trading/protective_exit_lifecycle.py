"""Offline lifecycle model. No broker writes or live ownership authorization."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum


class Stage(StrEnum):
    PREPARED = "PREPARED"
    SUBMITTING = "SUBMITTING"
    UNKNOWN = "UNKNOWN"
    ACTIVE = "ACTIVE"
    TERMINAL = "TERMINAL"


@dataclass(frozen=True)
class Leg:
    client_id: str
    stage: Stage = Stage.PREPARED
    exchange_id: str | None = None
    filled: Decimal = Decimal("0")

    def begin(self) -> Leg:
        if self.stage != Stage.PREPARED:
            raise ValueError("submission already attempted")
        return replace(self, stage=Stage.SUBMITTING)

    def ambiguous(self) -> Leg:
        if self.stage != Stage.SUBMITTING:
            raise ValueError("invalid transition")
        return replace(self, stage=Stage.UNKNOWN)

    def observe(
        self, *, client_id: str, exchange_id: str, terminal: bool, filled: Decimal,
    ) -> Leg:
        if self.stage not in {Stage.SUBMITTING, Stage.UNKNOWN, Stage.ACTIVE, Stage.TERMINAL}:
            raise ValueError("no recorded attempt")
        if client_id != self.client_id or not exchange_id or self.exchange_id not in (None, exchange_id):
            raise ValueError("identity mismatch")
        if not filled.is_finite() or filled < self.filled:
            raise ValueError("invalid fill progression")
        if self.stage == Stage.TERMINAL and (not terminal or filled != self.filled):
            raise ValueError("terminal observation changed")
        return replace(
            self, stage=Stage.TERMINAL if terminal else Stage.ACTIVE,
            exchange_id=exchange_id, filled=filled,
        )


def new_legs(account_binding: str, entry_id: str, generation: int) -> tuple[Leg, Leg]:
    if not account_binding or not entry_id or type(generation) is not int or generation < 1:
        raise ValueError("invalid lifecycle identity")
    identity = json.dumps([account_binding, entry_id, generation], separators=(",", ":"))
    prefix = "px-" + hashlib.sha256(identity.encode()).hexdigest()[:28]
    return Leg(prefix + "-sl"), Leg(prefix + "-tp")


def review(
    sl: Leg, tp: Leg, *, original_quantity: Decimal, remaining_quantity: Decimal,
    fills_verified: bool,
) -> dict[str, object]:
    """Review normalized simulated observations, not raw Binance responses."""
    if (
        not original_quantity.is_finite() or not remaining_quantity.is_finite()
        or original_quantity <= 0 or not 0 <= remaining_quantity <= original_quantity
        or sl.client_id == tp.client_id
        or (sl.exchange_id is not None and sl.exchange_id == tp.exchange_id)
        or any(not leg.filled.is_finite() or leg.filled < 0 for leg in (sl, tp))
    ):
        raise ValueError("invalid lifecycle evidence")
    total = sl.filled + tp.filled
    consistent = total + remaining_quantity == original_quantity
    terminal = all(leg.stage == Stage.TERMINAL for leg in (sl, tp))
    ambiguous = any(leg.stage in {Stage.SUBMITTING, Stage.UNKNOWN} for leg in (sl, tp))
    cleanup = remaining_quantity == 0 and not terminal
    return {
        "stage": "SIMULATED_RECONCILED" if (
            terminal and consistent and fills_verified and remaining_quantity == 0
        ) else "REVIEW_REQUIRED",
        "quantity_consistent": consistent,
        "ambiguous_submission": ambiguous,
        "sibling_cleanup_required": cleanup,
        "exclusive_ownership_verified": False,
        "submit_authorized": False,
        "cancel_authorized": False,
        "restart_authorized": False,
    }
