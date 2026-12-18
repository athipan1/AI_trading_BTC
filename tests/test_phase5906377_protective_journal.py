from decimal import Decimal
from pathlib import Path

import pytest

from app.auto_trading.protective_exit_journal import RECORD, Journal
from app.auto_trading.protective_exit_lifecycle import Stage

KEY = ("sim-account", "entry-1", 1)


def test_crash_recovery(tmp_path: Path) -> None:
    directory = tmp_path / "journal"
    journal = Journal(directory)
    journal.prepare(*KEY, Decimal("0.0012"))
    journal.begin(*KEY, "sl")
    recovered = Journal(directory).recover(*KEY)
    assert recovered.sl.stage == Stage.UNKNOWN
    assert recovered.tp.stage == Stage.PREPARED
    assert Journal(directory).recover(*KEY) == recovered
    for leg in ("sl", "tp"):
        with pytest.raises(ValueError):
            Journal(directory).begin(*KEY, leg)


def test_observation_after_recovery(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal")
    initial = journal.prepare(*KEY, Decimal("1"))
    journal.begin(*KEY, "sl")
    journal.recover(*KEY)
    result = journal.observe(
        *KEY, "sl", client_id=initial.sl.client_id, exchange_id="123",
        terminal=False, filled=Decimal("0"),
    )
    assert result.sl.stage == Stage.ACTIVE
    assert journal.begin(*KEY, "tp").tp.stage == Stage.SUBMITTING


def test_no_overwrite_or_identity_change(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal")
    initial = journal.prepare(*KEY, Decimal("1"))
    with pytest.raises(ValueError):
        journal.prepare(*KEY, Decimal("2"))
    with pytest.raises(ValueError):
        journal.recover("other", "entry-1", 1)
    assert journal.recover(*KEY) == initial


def test_corrupt_record_blocks(tmp_path: Path) -> None:
    directory = tmp_path / "journal"
    journal = Journal(directory)
    journal.prepare(*KEY, Decimal("1"))
    (directory / RECORD).write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        journal.recover(*KEY)
    with pytest.raises(ValueError):
        journal.prepare(*KEY, Decimal("1"))


def test_overfill_rejected(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal")
    initial = journal.prepare(*KEY, Decimal("1"))
    journal.begin(*KEY, "sl")
    with pytest.raises(ValueError):
        journal.observe(
            *KEY, "sl", client_id=initial.sl.client_id, exchange_id="123",
            terminal=True, filled=Decimal("2"),
        )
    assert journal.recover(*KEY).sl.stage == Stage.UNKNOWN


def test_terminal_blocks_sibling_submission(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "journal")
    initial = journal.prepare(*KEY, Decimal("1"))
    journal.begin(*KEY, "sl")
    journal.observe(
        *KEY, "sl", client_id=initial.sl.client_id, exchange_id="123",
        terminal=True, filled=Decimal("1"),
    )
    with pytest.raises(ValueError):
        journal.begin(*KEY, "tp")
