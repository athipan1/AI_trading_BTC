"""Phase 5.8.0 causal reference-signal comparison. No order or portfolio mutation."""
from __future__ import annotations

from typing import Any

from app.models import Candle, TradeAction
from app.research.candidate_v2 import CandidateV2ReplayStrategy, EntryQualityPolicy
from app.research.entry_features import build_entry_time_features
from app.research.historical_replay import canonical_replay_strategies
from app.research.portfolio_oos_ledger import HOUR_MS, digest
from app.risk.engine import RiskEngine

WINDOW = 300
REFERENCE_EQUITY = 10_000.0
RISK = {"risk_per_trade_pct": 0.005, "max_position_notional_pct": 0.25, "min_reward_risk": 1.5}
ENTRIES = (TradeAction.BUY, TradeAction.SHORT)


def compare(candles: list[Candle], policy: EntryQualityPolicy, *, closed_until_ms: int) -> dict[str, Any]:
    """Exactly 300 fully closed Spot H1 bars, no future price or open production positions."""
    if closed_until_ms % HOUR_MS or len(candles) != WINDOW or any(
        b.timestamp_ms != closed_until_ms - (WINDOW - i) * HOUR_MS
        or b.low > min(b.open, b.close) or b.high < max(b.open, b.close)
        or b.low > b.high
        for i, b in enumerate(candles)
    ):
        raise ValueError("complete chronological closed H1 window required")
    features = build_entry_time_features(candles)
    comparisons = []
    for base in canonical_replay_strategies():
        reference = base.analyze(candles, "BTC/USDT", "1h")
        candidate = CandidateV2ReplayStrategy(base, policy).analyze(candles, "BTC/USDT", "1h")
        if reference.action not in ENTRIES and candidate.action != reference.action:
            raise ValueError("candidate changed a non-entry signal")
        if reference.action in ENTRIES and candidate.action not in (reference.action, TradeAction.HOLD):
            raise ValueError("candidate introduced an unauthorized signal")
        risk = None
        if candidate.action in ENTRIES:
            risk = RiskEngine(**RISK).evaluate_entry(candidate, REFERENCE_EQUITY).model_dump(mode="json")
        comparisons.append({
            "strategy_id": base.strategy_id,
            "reference": reference.model_dump(mode="json"),
            "candidate": candidate.model_dump(mode="json"),
            "reference_entry": reference.action in ENTRIES,
            "agreement": reference.action == candidate.action,
            "filtered_entry": reference.action in ENTRIES and candidate.action == TradeAction.HOLD,
            "indicative_risk": risk,
        })
    return {
        "closed_until_ms": closed_until_ms,
        "candle_open_ms": candles[-1].timestamp_ms,
        "input_sha256": digest([b.model_dump(mode="json") for b in candles]),
        "features": features,
        "policy_hash": digest(policy.to_dict()),
        "comparisons": comparisons,
        "reference_equity_usdt": REFERENCE_EQUITY,
        "research_only": True, "trade_execution": False, "promotion_allowed": False,
        "basis": "CANONICAL_REFERENCE_SIGNAL_NOT_PRODUCTION_ORDER",
    }
