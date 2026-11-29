"""Prospective portfolio evidence; never reads V1/V2 forward trade stores."""
from __future__ import annotations

import hashlib
import sys
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

from app.models import Candle, TradeSignal
from app.research.binance_public_ohlcv import BinancePublicOHLCV
from app.research.candidate_v2 import CandidateV2ReplayStrategy, EntryQualityPolicy
from app.research.candidate_v2_research import CandidateV2Research
from app.research.execution_realism import ExecutionRealismConfig, ExecutionRealismReplay
from app.research.historical_replay import ReplayStrategy, canonical_replay_strategies
from app.research.portfolio_oos_ledger import (
    ACCOUNTS,
    HOUR_MS,
    MAX_HOURS,
    SCHEMA,
    append_rows,
    connect,
    digest,
    heartbeat,
    initialize,
    read_pin,
    read_rows,
)
from app.research.portfolio_simulation import PortfolioConfig, PortfolioSimulation

WARMUP_HOURS = 300


def code_pin() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    paths = (
        "app/models.py", "app/features/indicators.py",
        "app/strategies/triple_ema_breakout.py", "app/strategies/triple_ema_short.py",
        "app/research/entry_features.py", "app/research/historical_replay.py",
        "app/research/candidate_v2.py", "app/research/execution_realism.py",
        "app/research/portfolio_simulation.py", "app/research/binance_public_ohlcv.py",
        "app/research/portfolio_oos_ledger.py", "app/research/portfolio_forward.py",
    )
    return {
        "sources": {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in paths},
        "python": sys.version.split()[0],
        "pydantic": version("pydantic"),
    }


def first_eligible(now: datetime) -> int:
    if now.tzinfo is None:
        raise ValueError("freeze requires timezone-aware UTC time")
    return (int(now.timestamp() * 1000) // HOUR_MS + 1) * HOUR_MS


def stress_config(execution: ExecutionRealismConfig) -> ExecutionRealismConfig:
    return replace(
        execution, fee_rate=min(0.02, execution.fee_rate * 2),
        slippage_bps=min(100, execution.slippage_bps * 3),
        stop_extra_slippage_bps=min(100, execution.stop_extra_slippage_bps * 3),
        gap_extra_slippage_bps=min(100, execution.gap_extra_slippage_bps * 3),
    )


def freeze(path: Path, manifest: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    CandidateV2Research().forward_validate([], manifest=manifest)
    current = now or datetime.now(UTC)
    start = first_eligible(current)
    candidate_freeze = datetime.fromisoformat(manifest["frozen_at"].replace("Z", "+00:00"))
    if current <= candidate_freeze:
        raise ValueError("portfolio experiment must freeze after Candidate V2")
    execution = ExecutionRealismConfig()
    pin = {
        "schema_version": SCHEMA, "frozen_at": current.astimezone(UTC).isoformat(),
        "first_eligible_ms": start, "warmup_hours": WARMUP_HOURS, "max_hours": MAX_HOURS,
        "manifest_hash": manifest["manifest_hash"], "policy_hash": manifest["selected_policy_hash"],
        "policy": manifest["selected_policy"], "portfolio": asdict(PortfolioConfig()),
        "execution": asdict(execution), "stress_execution": asdict(stress_config(execution)),
        "code_pin": code_pin(), "source": "binance_public_spot_btcusdt_h1",
        "research_only": True, "promotion_allowed": False,
    }
    initialize(path, pin)
    return pin


class ProspectiveStrategy:
    """Warmup bars cannot generate orders or advance strategy state."""

    def __init__(self, base: ReplayStrategy) -> None:
        self.base = base
        self.strategy_id = base.strategy_id
        # 300 historical warmup bars, first decision on the NEXT full H1 bar.
        self.min_candles = max(base.min_candles, WARMUP_HOURS + 1)

    def analyze(self, candles: list[Candle], symbol: str, timeframe: str) -> TradeSignal:
        if len(candles) < self.min_candles:
            raise ValueError("pre-freeze signal forbidden")
        return self.base.analyze(candles, symbol, timeframe)


def _validate_pin(pin: dict[str, Any], manifest: dict[str, Any]) -> None:
    CandidateV2Research().forward_validate([], manifest=manifest)
    if (
        pin["manifest_hash"] != manifest["manifest_hash"]
        or pin["policy_hash"] != manifest["selected_policy_hash"]
        or pin["policy"] != manifest["selected_policy"]
        or pin["code_pin"] != code_pin()
        or pin["warmup_hours"] != WARMUP_HOURS or pin["max_hours"] != MAX_HOURS
        or pin["first_eligible_ms"] != first_eligible(datetime.fromisoformat(pin["frozen_at"]))
    ):
        raise ValueError("frozen manifest, source code or environment changed; do not refreeze")


def _candle_row(bar: Candle) -> list[int | float]:
    return [bar.timestamp_ms, bar.open, bar.high, bar.low, bar.close, bar.volume]


def replay_rows(candles: list[Candle], pin: dict[str, Any], until: int) -> list[dict[str, Any]]:
    start = pin["first_eligible_ms"]
    since = start - WARMUP_HOURS * HOUR_MS
    if until % HOUR_MS or until < start or until > start + MAX_HOURS * HOUR_MS:
        raise ValueError("invalid frozen replay boundary")
    if len(candles) != (until - since) // HOUR_MS or any(
        bar.timestamp_ms != since + i * HOUR_MS for i, bar in enumerate(candles)
    ):
        raise ValueError("missing, duplicate or out-of-order H1 candles")
    ExecutionRealismReplay._validate_bars(candles)
    if any(min(b.open, b.high, b.low, b.close) <= 0 or b.volume < 0 for b in candles):
        raise ValueError("invalid OHLCV domain")
    # Phase 5.7.6 requires at least one bar after the initial decision.
    # Wait for two complete post-freeze bars; then persist both, including the
    # first bar's no-position observation. No pre-freeze trades can exist.
    if until < start + 2 * HOUR_MS:
        return []
    source_hash = digest([_candle_row(b) for b in candles[:WARMUP_HOURS]])
    rows = []
    for bar in candles[WARMUP_HOURS:]:
        source_hash = digest([source_hash, _candle_row(bar)])
        rows.append({"hour_ms": bar.timestamp_ms, "source_prefix_hash": source_hash, "accounts": {}})
    indexed = {row["hour_ms"]: row for row in rows}
    policy = EntryQualityPolicy(**pin["policy"])
    portfolio = PortfolioConfig(**pin["portfolio"])
    for name in ACCOUNTS:
        strategies = canonical_replay_strategies()
        if name.startswith("candidate_v2"):
            strategies = tuple(CandidateV2ReplayStrategy(s, policy) for s in strategies)
        wrapped = tuple(ProspectiveStrategy(s) for s in strategies)
        cfg = ExecutionRealismConfig(**pin["stress_execution" if name.endswith("_stress") else "execution"])
        result = PortfolioSimulation(cfg, portfolio).run(candles, wrapped)
        trades_by_hour: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for trade in result["trades"]:
            decision = int(datetime.fromisoformat(trade["decision_at"]).timestamp() * 1000)
            closed = int(datetime.fromisoformat(trade["closed_at"]).timestamp() * 1000)
            if decision < start or trade["opened_at_ms"] != decision + HOUR_MS or closed not in indexed:
                raise ValueError("non-prospective trade in replay")
            trades_by_hour[closed].append(trade)
        marks_by_hour: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for mark in result["equity_curve"]:
            if mark["timestamp_ms"] >= start:
                marks_by_hour[mark["timestamp_ms"]].append(mark)
        for timestamp, row in indexed.items():
            marks = marks_by_hour[timestamp]
            last = marks[-1]
            if last["stage"] != "CLOSE":
                raise ValueError("missing closing portfolio mark")
            row["accounts"][name] = {
                "equity_usdt": last["equity_usdt"], "realized_cash_usdt": last["realized_cash_usdt"],
                "max_sampled_drawdown": max(m["drawdown"] for m in marks),
                "open_positions": last["open_positions"], "halted": last["halted"],
                "gross_exposure_usdt": last["gross_exposure_usdt"],
                "reserved_initial_risk_usdt": last["reserved_initial_risk_usdt"],
                "marks_hash": digest(marks), "trades": trades_by_hour[timestamp],
            }
    return rows


def accumulate(
    path: Path, manifest: dict[str, Any], market: BinancePublicOHLCV,
    *, now: datetime | None = None,
) -> int:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("clock must be timezone aware")
    with closing(connect(path)) as db:
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                pin = read_pin(db)
                _validate_pin(pin, manifest)
                old = read_rows(db, pin)
                start = pin["first_eligible_ms"]
                latest = int(current.timestamp() * 1000) // HOUR_MS * HOUR_MS
                until = min(latest, start + MAX_HOURS * HOUR_MS)
                if old and until < old[-1]["hour_ms"] + HOUR_MS:
                    raise ValueError("clock moved behind committed evidence")
                if until < start + 2 * HOUR_MS or (old and until == old[-1]["hour_ms"] + HOUR_MS):
                    heartbeat(db, "SUCCESS")
                    return 0
                candles = market.fetch_range(
                    "BTC/USDT", "1h", since_ms=start - WARMUP_HOURS * HOUR_MS, until_ms=until,
                )
                rows = replay_rows(candles, pin, until)
                count = append_rows(db, pin, old, rows)
                heartbeat(db, "SUCCESS")
                return count
        except Exception:
            # Evidence transaction has rolled back. Health is separate mutable telemetry.
            with db:
                heartbeat(db, "ERROR")
            raise
