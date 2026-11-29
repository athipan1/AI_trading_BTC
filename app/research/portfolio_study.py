"""Discovery-only paired capital stress study; immutable V2 policy."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.models import Candle
from app.research.candidate_v2 import CandidateV2ReplayStrategy, EntryQualityPolicy
from app.research.candidate_v2_research import CandidateV2Research
from app.research.execution_realism import ExecutionRealismConfig, ExecutionRealismReplay
from app.research.execution_realism_study import ExecutionRealismStudy
from app.research.historical_replay import canonical_replay_strategies
from app.research.portfolio_simulation import PortfolioConfig, PortfolioSimulation


def validate_scope(manifest: dict[str, Any], since: int, until: int) -> None:
    CandidateV2Research().forward_validate([], manifest=manifest)
    hour = ExecutionRealismReplay.HOUR_MS
    cutoff = int(ExecutionRealismStudy._time(manifest["discovery_cutoff"]).timestamp() * 1000)
    freeze = int(ExecutionRealismStudy._time(manifest["frozen_at"]).timestamp() * 1000)
    if since < 0 or since >= until or since % hour or until % hour or until - since > 5000 * hour:
        raise ValueError("invalid UTC H1 study range")
    if until > cutoff or until >= freeze:
        raise ValueError("Phase 5.7.6 cannot consume forward/OOS candles")


def run_portfolio_study(
    candles: list[Candle], manifest: dict[str, Any], execution: ExecutionRealismConfig,
    portfolio: PortfolioConfig, since: int, until: int, source: str,
) -> dict[str, Any]:
    validate_scope(manifest, since, until)
    hour = ExecutionRealismReplay.HOUR_MS
    if len(candles) != (until - since) // hour or any(
        bar.timestamp_ms != since + index * hour for index, bar in enumerate(candles)
    ):
        raise ValueError("complete contiguous H1 range required; no gap resets in capital ledger")
    policy = EntryQualityPolicy(**manifest["selected_policy"])
    stress = replace(
        execution,
        fee_rate=min(0.02, execution.fee_rate * 2),
        slippage_bps=min(100, execution.slippage_bps * 3),
        stop_extra_slippage_bps=min(100, execution.stop_extra_slippage_bps * 3),
        gap_extra_slippage_bps=min(100, execution.gap_extra_slippage_bps * 3),
    )
    results = {}
    for name, assumptions in (("base", execution), ("cost_stress", stress)):
        results[name] = {
            "canonical": PortfolioSimulation(assumptions, portfolio).run(
                candles, canonical_replay_strategies(),
            ),
            "candidate_v2": PortfolioSimulation(assumptions, portfolio).run(
                candles, tuple(
                    CandidateV2ReplayStrategy(strategy, policy)
                    for strategy in canonical_replay_strategies()
                ),
            ),
        }
    return {
        "schema_version": "phase576_portfolio_study_v1", "phase": "5.7.6",
        "research_only": True, "trade_execution": False, "promotion_allowed": False,
        "production_mutation": False, "oos_retuning_performed": False,
        "data_scope": "HISTORICAL_DISCOVERY_ONLY_NOT_FRESH_OOS",
        "manifest_hash": manifest["manifest_hash"],
        "policy_hash": manifest["selected_policy_hash"],
        "source": source, "since_ms": since, "until_exclusive_ms": until,
        "source_ohlcv_sha256": ExecutionRealismStudy._hash([
            [b.timestamp_ms, b.open, b.high, b.low, b.close, b.volume] for b in candles
        ]),
        "scenarios": results,
    }
