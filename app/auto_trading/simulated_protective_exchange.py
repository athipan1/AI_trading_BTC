"""In-memory exchange simulator only; no network or credentials."""

from __future__ import annotations

from decimal import Decimal

from app.auto_trading.futures_protective_cutover import protection_plan
from app.auto_trading.protective_exit_journal import Intent, Journal
from app.auto_trading.protective_exit_lifecycle import Stage, new_legs

Identity = tuple[str, str, int]
Payload = tuple[tuple[str, str], ...]


def prepare(
    journal: Journal, identity: Identity, quantity: Decimal, stop: Decimal,
    target: Decimal, price: Decimal, tick: Decimal,
) -> Intent:
    plan = protection_plan(quantity, stop, target, price, tick)
    legs = new_legs(*identity)
    payloads = tuple(
        tuple(sorted({**row, "clientAlgoId": leg.client_id}.items()))
        for row, leg in zip(plan, legs, strict=True)
    )
    return journal.prepare(*identity, quantity, payloads=payloads)


class SimulatedExchange:
    def __init__(self) -> None:
        self.orders: dict[tuple[str, str], tuple[Payload, str]] = {}
        self.submit_calls = 0

    def submit(self, account: str, payload: Payload, *, lose_response: bool = False) -> str:
        self.submit_calls += 1
        key = (account, dict(payload)["clientAlgoId"])
        if key in self.orders:
            raise ValueError("duplicate submission")
        exchange_id = str(self.submit_calls)
        self.orders[key] = (payload, exchange_id)
        if lose_response:
            raise TimeoutError("simulated accepted order with lost response")
        return exchange_id

    def query(self, account: str, client_id: str) -> tuple[Payload, str] | None:
        return self.orders.get((account, client_id))


def submit(
    journal: Journal, identity: Identity, leg: str, exchange: SimulatedExchange, *,
    lose_response: bool = False,
) -> Intent:
    if type(exchange) is not SimulatedExchange or leg not in {"sl", "tp"}:
        raise ValueError("simulation only")
    intent = journal.recover(*identity)
    if not intent.payloads:
        raise ValueError("complete payload required")
    intent = journal.begin(*identity, leg)
    payload = intent.payloads[0 if leg == "sl" else 1]
    exchange_id = exchange.submit(identity[0], payload, lose_response=lose_response)
    return journal.observe(
        *identity, leg, client_id=getattr(intent, leg).client_id,
        exchange_id=exchange_id, terminal=False, filled=Decimal("0"),
    )


def recover(journal: Journal, identity: Identity, exchange: SimulatedExchange) -> Intent:
    if type(exchange) is not SimulatedExchange:
        raise ValueError("simulation only")
    intent = journal.recover(*identity)
    if not intent.payloads:
        raise ValueError("complete payload required")
    for index, name in enumerate(("sl", "tp")):
        leg = getattr(intent, name)
        if leg.stage != Stage.UNKNOWN:
            continue
        found = exchange.query(identity[0], leg.client_id)
        if found is None:
            continue  # Absence is not proof of rejection.
        payload, exchange_id = found
        if payload != intent.payloads[index]:
            raise ValueError("exchange payload mismatch")
        intent = journal.observe(
            *identity, name, client_id=leg.client_id, exchange_id=exchange_id,
            terminal=False, filled=Decimal("0"),
        )
    return intent
