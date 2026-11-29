"""Read-only projection and isolated notification policy."""
from __future__ import annotations

from pathlib import Path

from app.research.promotion_observability import PromotionGateObservability
from app.research.research_operations import ResearchOperationsProjection
from scripts.run_phase577_monitor import alert_health, monitor_once


def test_missing_portfolio_is_independent_of_v1_v2(tmp_path: Path) -> None:
    path = tmp_path / "phase577_portfolio_oos.sqlite3"
    result = ResearchOperationsProjection(
        promotion_observability=PromotionGateObservability(tmp_path / "promotion.json"),
        integrity_report_path=tmp_path / "integrity.json",
        checkpoint_path=tmp_path / "checkpoint.json",
        scheduler_state_path=tmp_path / "scheduler.json",
        portfolio_oos_path=path,
    ).snapshot()
    assert result["portfolio_oos"]["operational_state"] == "MISSING"
    assert result["portfolio_oos"]["promotion_allowed"] is False
    assert "forward_oos" in result and "candidate_v2" in result
    assert not path.exists()
    assert monitor_once(path)["operational_state"] == "MISSING"
    assert not path.exists()


def test_alert_level_keeps_breaker_separate_from_health() -> None:
    assert alert_health({"operational_state": "STALE"})["operational_state"] == "CRITICAL"
    assert alert_health({"operational_state": "WAITING"})["operational_state"] == "WAITING"
    health = alert_health({
        "operational_state": "HEALTHY",
        "accounts": {"candidate_v2": {"circuit_breaker_latched": True}},
    })
    assert health["operational_state"] == "WARNING"
    assert health["halted"] == ["candidate_v2"]
