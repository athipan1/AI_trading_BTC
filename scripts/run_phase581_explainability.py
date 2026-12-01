"""Offline demonstration and read-only explanation status."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.models import MarketRegime, TradeAction, TradeSignal
from app.research.candidate_v2 import POLICIES
from app.research.shadow_explainability import explain, snapshot
from app.research.shadow_journal import snapshot as shadow_snapshot
from scripts.run_phase580_shadow import demo


def fixture() -> dict[str, Any]:
    record = demo()
    entry = TradeSignal(
        symbol="BTC/USDT", timeframe="1h", action=TradeAction.BUY, confidence=0.5,
        regime=MarketRegime.BULL_TREND, entry_price=100, stop_loss=95, take_profit=110,
        reasons=["synthetic entry fixture"],
    )
    filtered = entry.model_copy(update={
        "action": TradeAction.HOLD, "entry_price": None, "stop_loss": None, "take_profit": None,
        "reasons": ["Phase 5.7.2 research quality filter: confirmed rejected entry"],
    })
    record["features"] = {
        "trend_strength_atr": 1.5, "volume_ratio_20": 0.72, "atr_pct": 0.02,
        "rsi_14": 55, "ema20_slope_3": 0.01, "ema50_slope_3": 0.01,
    }
    record["comparisons"][0] = {
        "strategy_id": "triple_ema", "reference": entry.model_dump(mode="json"),
        "candidate": filtered.model_dump(mode="json"), "reference_entry": True,
        "agreement": False, "filtered_entry": True, "indicative_risk": None,
    }
    record["input_sha256"] = "SYNTHETIC_PREDICATE_FIXTURE_NO_CANDLE_INPUT"
    return record


def offline_demo() -> dict[str, Any]:
    return {
        "mode": "SYNTHETIC_OFFLINE_DEMO_NOT_EVIDENCE",
        "shadow_demo": explain(demo(), POLICIES[1]),
        "synthetic_filter_fixture": explain(fixture(), POLICIES[1]),
        "research_only": True, "trade_execution": False, "promotion_allowed": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "status"))
    parser.add_argument("--directory", default="state/research")
    args = parser.parse_args()
    ledger = Path(args.directory) / "phase577_portfolio_oos.sqlite3"
    report = offline_demo() if args.mode == "demo" else snapshot(ledger, shadow_snapshot(ledger))
    print(json.dumps(report, indent=2, allow_nan=False))
    return int(report.get("state") == "INVALID")


if __name__ == "__main__":
    raise SystemExit(main())
