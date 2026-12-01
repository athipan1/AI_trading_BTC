"""Read-only rule trace of verified Phase 5.8.0 comparisons."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from app.models import TradeAction, TradeSignal
from app.research.candidate_v2 import EntryQualityPolicy
from app.research.portfolio_oos_ledger import connect, digest, read_pin
from app.research.shadow_engine import ENTRIES, REFERENCE_EQUITY, RISK
from app.risk.engine import RiskEngine

SCHEMA = "phase581_shadow_explanation_v1"


def _check(
    name: str, value: Any, operator: str, threshold: Any, passed: bool | None,
) -> dict[str, Any]:
    return {
        "name": name, "observed": value, "operator": operator, "threshold": threshold,
        "status": "MISSING" if passed is None else "PASS" if passed else "FAIL",
    }


def policy_checks(
    policy: EntryQualityPolicy, features: dict[str, Any], signal: TradeSignal,
) -> list[dict[str, Any]]:
    """Display frozen predicates, with parity checked against the authoritative policy."""
    if signal.action not in ENTRIES:
        return []
    long = signal.action == TradeAction.BUY
    trend = policy._number(features.get("trend_strength_atr"))
    volume = policy._number(features.get("volume_ratio_20"))
    atr = policy._number(features.get("atr_pct"))
    rsi = policy._number(features.get("rsi_14"))
    slope20 = policy._number(features.get("ema20_slope_3"))
    slope50 = policy._number(features.get("ema50_slope_3"))
    regime = "BULL_TREND" if long else "BEAR_TREND"
    low, high = (40, policy.max_long_rsi) if long else (policy.min_short_rsi, 60)
    op = ">" if long else "<"
    return [
        _check("market_regime", signal.regime.value, "==", regime, signal.regime.value == regime),
        _check("trend_strength_atr", trend, ">=", policy.min_trend_strength_atr,
               None if trend is None else trend >= policy.min_trend_strength_atr),
        _check("volume_ratio_20", volume, ">=", policy.min_volume_ratio,
               None if volume is None else volume >= policy.min_volume_ratio),
        _check("atr_pct", atr, "between_inclusive", [policy.min_atr_pct, policy.max_atr_pct],
               None if atr is None else policy.min_atr_pct <= atr <= policy.max_atr_pct),
        _check("rsi_14", rsi, "between_inclusive", [low, high],
               None if rsi is None else low <= rsi <= high),
        _check("ema20_slope_3", slope20, op, 0,
               None if slope20 is None else (slope20 > 0 if long else slope20 < 0)),
        _check("ema50_slope_3", slope50, op, 0,
               None if slope50 is None else (slope50 > 0 if long else slope50 < 0)),
    ]


def _explain_comparison(
    item: dict[str, Any], features: dict[str, Any], policy: EntryQualityPolicy,
) -> dict[str, Any]:
    reference = TradeSignal.model_validate(item["reference"])
    candidate = TradeSignal.model_validate(item["candidate"])
    entry = reference.action in ENTRIES
    checks = policy_checks(policy, features, reference)
    if entry:
        side = "buy" if reference.action == TradeAction.BUY else "sell"
        passed = policy.passes(features, side=side, regime=reference.regime.value)
        if passed != all(check["status"] == "PASS" for check in checks):
            raise ValueError("explanation disagrees with authoritative policy")
        expected = reference.action if passed else TradeAction.HOLD
        policy_state = "PASS" if passed else "FAIL"
        reason = "ENTRY_ACCEPTED" if passed else "ENTRY_FILTERED"
        if passed and candidate != reference:
            raise ValueError("accepted candidate differs from reference")
        if not passed and any(
            getattr(candidate, field) is not None
            for field in ("entry_price", "stop_loss", "take_profit", "risk_reward")
        ):
            raise ValueError("filtered candidate contains entry levels")
    else:
        expected = reference.action
        policy_state = "NOT_APPLICABLE"
        reason = "REFERENCE_EXIT" if expected == TradeAction.EXIT else "REFERENCE_HOLD"
        if candidate != reference:
            raise ValueError("non-entry candidate differs from reference")
    filtered = entry and expected == TradeAction.HOLD
    if (
        candidate.action != expected
        or candidate.symbol != reference.symbol or candidate.timeframe != reference.timeframe
        or candidate.regime != reference.regime
        or reference.symbol != "BTC/USDT" or reference.timeframe != "1h"
        or item["reference_entry"] is not entry
        or item["agreement"] is not (reference.action == candidate.action)
        or item["filtered_entry"] is not filtered
    ):
        raise ValueError("recorded comparison disagrees with authoritative policy")
    risk = item["indicative_risk"]
    if candidate.action in ENTRIES:
        verified = RiskEngine(**RISK).evaluate_entry(candidate, REFERENCE_EQUITY).model_dump(mode="json")
        if risk != verified:
            raise ValueError("recorded indicative risk mismatch")
        risk_state = "PASS" if verified["approved"] else "FAIL"
    else:
        if risk is not None:
            raise ValueError("unexpected risk on non-entry")
        risk_state = "NOT_APPLICABLE"
    return {
        "strategy_id": item["strategy_id"], "reference_action": reference.action.value,
        "candidate_action": candidate.action.value, "reason_code": reason,
        "policy_state": policy_state, "checks": checks,
        "failed_checks": [c["name"] for c in checks if c["status"] != "PASS"],
        "reference_reasons": reference.reasons, "candidate_reasons": candidate.reasons,
        "indicative_risk_state": risk_state, "indicative_risk": risk,
        "reference_confidence": reference.confidence, "candidate_confidence": candidate.confidence,
        "entry_price": candidate.entry_price if candidate.action in ENTRIES else None,
        "stop_loss": candidate.stop_loss if candidate.action in ENTRIES else None,
        "take_profit": candidate.take_profit if candidate.action in ENTRIES else None,
        "trade_execution": False,
    }


def _base(state: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA, "phase": "5.8.1", "state": state, "reason": reason,
        "research_only": True, "read_only": True, "trade_execution": False,
        "promotion_allowed": False,
    }


def explain(record: dict[str, Any], policy: EntryQualityPolicy) -> dict[str, Any]:
    """Pure projection; caller supplies a verified record or explicitly labeled fixture."""
    if (
        record["policy_hash"] != digest(policy.to_dict())
        or record["reference_equity_usdt"] != REFERENCE_EQUITY
        or record["research_only"] is not True or record["trade_execution"] is not False
        or record["promotion_allowed"] is not False
        or record["basis"] != "CANONICAL_REFERENCE_SIGNAL_NOT_PRODUCTION_ORDER"
    ):
        raise ValueError("foreign comparison or policy")
    items = record["comparisons"]
    if len(items) != 2 or {i["strategy_id"] for i in items} != {"triple_ema", "triple_ema_short"}:
        raise ValueError("expected both canonical reference strategies")
    return {
        **_base("EXPLAINED"),
        "basis": record["basis"], "policy_hash": record["policy_hash"], "policy_name": policy.name,
        "input_sha256": record["input_sha256"], "candle_open_ms": record["candle_open_ms"],
        "closed_until_ms": record["closed_until_ms"], "recorded_at_ms": record.get("recorded_at_ms"),
        "source_record_hash": digest(record), "reference_equity_usdt": REFERENCE_EQUITY,
        "comparisons": [_explain_comparison(i, record["features"], policy) for i in items],
        "limits": [
            "Derived rule trace, not model attribution or probability of profit.",
            "HOLD/EXIT without entry do not evaluate entry policy or risk.",
            "Risk excludes costs, portfolio exposure and position state.",
            "No observation or order authority is granted by an explanation.",
        ],
    }


def snapshot(ledger: Path, shadow: dict[str, Any]) -> dict[str, Any]:
    """Only the latest row exposed by the validated Phase 5.8.0 snapshot."""
    if shadow.get("state") in {"LOCKED", "INVALID", "NOT_CONFIGURED"}:
        return _base(str(shadow["state"]), shadow.get("reason"))
    if shadow.get("state") not in {"WAITING", "OBSERVED", "STALE"}:
        return _base("INVALID", "UNKNOWN_SHADOW_STATE")
    latest = shadow.get("latest")
    if latest is None:
        return _base("WAITING", "NO_RECORDED_DECISION")
    try:
        with closing(connect(ledger, readonly=True)) as db:
            pin = read_pin(db)
        if pin["policy_hash"] != digest(pin["policy"]):
            raise ValueError("invalid frozen policy hash")
        return {**explain(latest, EntryQualityPolicy(**pin["policy"])), "source_state": shadow["state"]}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return _base("INVALID", "EXPLANATION_INTEGRITY_MISMATCH")
