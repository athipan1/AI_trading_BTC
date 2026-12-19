from datetime import UTC, datetime, timedelta

import pytest

from app.auto_trading.futures_observer import fresh, run


@pytest.mark.parametrize("seconds, expected", [(0, True), (300, True), (301, False), (-1, False)])
def test_freshness(seconds: int, expected: bool) -> None:
    now = datetime.now(UTC)
    assert fresh({"checked_at": (now - timedelta(seconds=seconds)).isoformat()}, now) is expected


def test_missing_observer_blocks(tmp_path) -> None:
    result = run(tmp_path, {}, "bootstrap")
    assert result["reason"] == "CREDENTIAL_ISOLATION_UNVERIFIED"
    assert result["stop_authorized"] is False
    assert result["external_fence_verified"] is False
    assert not list(tmp_path.iterdir())


def test_unknown_command_blocks(tmp_path) -> None:
    assert run(tmp_path, {}, "retire")["stage"] == "BLOCKED"


def test_naive_timestamp_rejected() -> None:
    assert not fresh({"checked_at": "2026-01-01T00:00:00"}, datetime.now(UTC))
