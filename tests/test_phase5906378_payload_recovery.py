import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.auto_trading.protective_exit_journal import RECORD, Journal
from app.auto_trading.protective_exit_lifecycle import Stage
from app.auto_trading.simulated_protective_exchange import SimulatedExchange, prepare, recover, submit

KEY = ("sim-account", "entry-1", 1)


def setup_journal(tmp_path: Path) -> Journal:
    journal = Journal(tmp_path / "journal")
    prepare(journal, KEY, Decimal("1"), Decimal("110"), Decimal("90"), Decimal("100"), Decimal("1"))
    return journal


def test_lost_response(tmp_path: Path) -> None:
    journal = setup_journal(tmp_path)
    exchange = SimulatedExchange()
    with pytest.raises(TimeoutError):
        submit(journal, KEY, "sl", exchange, lose_response=True)
    restored = recover(Journal(journal.directory), KEY, exchange)
    assert restored.sl.stage == Stage.ACTIVE
    assert recover(journal, KEY, exchange) == restored
    with pytest.raises(ValueError):
        submit(journal, KEY, "sl", exchange)
    assert exchange.submit_calls == 1


def test_crash_before_transport(tmp_path: Path) -> None:
    journal = setup_journal(tmp_path)
    journal.begin(*KEY, "sl")
    exchange = SimulatedExchange()
    assert recover(journal, KEY, exchange).sl.stage == Stage.UNKNOWN
    with pytest.raises(ValueError):
        submit(journal, KEY, "tp", exchange)
    assert exchange.submit_calls == 0


def test_payload_tamper(tmp_path: Path) -> None:
    journal = setup_journal(tmp_path)
    path = journal.directory / RECORD
    row = json.loads(path.read_text())
    row["payloads"][0][0][1] = "changed"
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError):
        recover(journal, KEY, SimulatedExchange())


def test_legacy_payload_blocked(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal")
    journal.prepare(*KEY, Decimal("1"))
    exchange = SimulatedExchange()
    with pytest.raises(ValueError):
        submit(journal, KEY, "sl", exchange)
    assert exchange.submit_calls == 0


def test_both_legs(tmp_path: Path) -> None:
    journal = setup_journal(tmp_path)
    exchange = SimulatedExchange()
    submit(journal, KEY, "sl", exchange)
    result = submit(journal, KEY, "tp", exchange)
    assert result.sl.stage == result.tp.stage == Stage.ACTIVE
    assert exchange.submit_calls == 2
