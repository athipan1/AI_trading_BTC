"""Rule trace parity, no state mutation, and fail-closed projection."""
from __future__ import annotations

from copy import deepcopy
from itertools import product
from pathlib import Path

import pytest

from app.models import MarketRegime, TradeAction, TradeSignal
from app.research.candidate_v2 import POLICIES, EntryQualityPolicy
from app.research.portfolio_oos_ledger import SCHEMA, digest, initialize
from app.research.promotion_observability import PromotionGateObservability
from app.research.research_operations import ResearchOperationsProjection
from app.research.shadow_engine import REFERENCE_EQUITY, RISK
from app.research.shadow_explainability import explain, policy_checks, snapshot
from app.risk.engine import RiskEngine
from scripts.run_phase581_explainability import fixture, offline_demo


def test_synthetic_demo_and_filter_reason() -> None:
    report = offline_demo()
    assert report["mode"] == "SYNTHETIC_OFFLINE_DEMO_NOT_EVIDENCE"
    normal = report["shadow_demo"]["comparisons"]
    assert all(x["policy_state"] == "NOT_APPLICABLE" and not x["checks"] for x in normal)
    row = report["synthetic_filter_fixture"]["comparisons"][0]
    assert row["candidate_action"] == "HOLD"
    assert row["failed_checks"] == ["volume_ratio_20"]
    assert row["indicative_risk_state"] == "NOT_APPLICABLE"
    assert report["trade_execution"] is False


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("action", [TradeAction.BUY, TradeAction.SHORT])
def test_predicate_parity(policy: EntryQualityPolicy, action: TradeAction) -> None:
    for regime, trend, volume, atr, rsi, slope in product(
        MarketRegime, (None, 0.1, 1.2, 3), (None, 0.5, 1.0),
        (0, 0.001, 0.06, 0.09), (28, 40, 60, 72, 100), (-0.1, 0, 0.1),
    ):
        signal = TradeSignal(
            symbol="BTC/USDT", timeframe="1h", action=action, confidence=0.5, regime=regime,
        )
        features = {
            "trend_strength_atr": trend, "volume_ratio_20": volume, "atr_pct": atr,
            "rsi_14": rsi, "ema20_slope_3": slope, "ema50_slope_3": slope,
        }
        checks = policy_checks(policy, features, signal)
        assert all(c["status"] == "PASS" for c in checks) == policy.passes(
            features, side="buy" if action == TradeAction.BUY else "sell", regime=regime.value,
        )


def test_accepted_and_risk_rejected_are_distinct() -> None:
    record = fixture()
    record["features"]["volume_ratio_20"] = 1.0
    item = record["comparisons"][0]
    item.update(candidate=deepcopy(item["reference"]), agreement=True, filtered_entry=False)
    signal = TradeSignal.model_validate(item["candidate"])
    item["indicative_risk"] = RiskEngine(**RISK).evaluate_entry(
        signal, REFERENCE_EQUITY,
    ).model_dump(mode="json")
    row = explain(record, POLICIES[1])["comparisons"][0]
    assert row["policy_state"] == row["indicative_risk_state"] == "PASS"
    item["candidate"]["stop_loss"] = item["reference"]["stop_loss"] = 105
    signal = TradeSignal.model_validate(item["candidate"])
    item["indicative_risk"] = RiskEngine(**RISK).evaluate_entry(
        signal, REFERENCE_EQUITY,
    ).model_dump(mode="json")
    row = explain(record, POLICIES[1])["comparisons"][0]
    assert row["policy_state"] == "PASS" and row["indicative_risk_state"] == "FAIL"
    item["indicative_risk"]["approved"] = True
    with pytest.raises(ValueError, match="risk mismatch"):
        explain(record, POLICIES[1])


def test_missing_inputs_and_inconsistent_decision() -> None:
    record = fixture()
    record["features"]["volume_ratio_20"] = None
    row = explain(record, POLICIES[1])["comparisons"][0]
    assert next(c for c in row["checks"] if c["name"] == "volume_ratio_20")["status"] == "MISSING"
    record["comparisons"][0]["candidate"]["action"] = "BUY"
    with pytest.raises(ValueError, match="recorded comparison"):
        explain(record, POLICIES[1])
    with pytest.raises(ValueError, match="foreign"):
        explain(record, POLICIES[0])


def test_projection_locked_and_stale_is_read_only(tmp_path: Path) -> None:
    ledger = tmp_path / "phase577_portfolio_oos.sqlite3"
    assert snapshot(ledger, {"state": "LOCKED"})["state"] == "LOCKED"
    assert not ledger.exists()
    policy = POLICIES[1].to_dict()
    initialize(ledger, {"schema_version": SCHEMA, "policy": policy, "policy_hash": digest(policy)})
    before = ledger.read_bytes()
    result = snapshot(ledger, {"state": "STALE", "latest": fixture()})
    assert result["state"] == "EXPLAINED" and result["source_state"] == "STALE"
    assert result["trade_execution"] is False
    bad = fixture()
    bad["policy_hash"] = "wrong"
    assert snapshot(ledger, {"state": "OBSERVED", "latest": bad})["state"] == "INVALID"
    assert ledger.read_bytes() == before


def test_operations_includes_locked_explanation(tmp_path: Path) -> None:
    ledger = tmp_path / "phase577_portfolio_oos.sqlite3"
    report = ResearchOperationsProjection(
        promotion_observability=PromotionGateObservability(tmp_path / "promotion.json"),
        integrity_report_path=tmp_path / "integrity.json",
        checkpoint_path=tmp_path / "checkpoint.json",
        scheduler_state_path=tmp_path / "scheduler.json",
        portfolio_oos_path=ledger,
    ).snapshot()
    assert report["shadow_trading"]["state"] == "LOCKED"
    assert report["shadow_explainability"]["state"] == "LOCKED"
    assert report["shadow_explainability"]["promotion_allowed"] is False
    assert not ledger.exists()
