from pathlib import Path

import pytest

from app.auto_trading.futures_permission import CONFIRM, REPORT, run, transition


def test_operator_sequence() -> None:
    stage = transition("prepare", "NONE", CONFIRM)
    assert stage == "OPERATOR_REVIEW_RECORDED"
    assert transition("report", stage, REPORT) == "OPERATOR_CHANGE_REPORTED"


@pytest.mark.parametrize(("command", "stage", "confirmation"), [
    ("prepare", "NONE", ""),
    ("report", "NONE", REPORT),
    ("report", "OPERATOR_CHANGE_REPORTED", REPORT),
    ("prepare", "OPERATOR_REVIEW_RECORDED", CONFIRM),
    ("report", "OPERATOR_REVIEW_RECORDED", CONFIRM),
])
def test_invalid_transition(command: str, stage: str, confirmation: str) -> None:
    with pytest.raises(ValueError):
        transition(command, stage, confirmation)


def test_missing_credentials_never_authorize(tmp_path: Path) -> None:
    result = run(tmp_path, {}, "prepare", CONFIRM)
    assert result["stage"] == "BLOCKED"
    assert result["reason"] == "CREDENTIAL_ISOLATION_UNVERIFIED"
    for key in ("revocation_verified", "revocation_authorized", "stop_authorized",
                "restart_authorized", "submit_authorized", "handoff_authorized"):
        assert result[key] is False
    assert not list(tmp_path.iterdir())
