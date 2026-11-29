"""Read-only Phase 5.7.6 discovery portfolio CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.research.binance_public_ohlcv import BinancePublicOHLCV
from app.research.execution_realism import ExecutionRealismConfig
from app.research.portfolio_simulation import PortfolioConfig
from app.research.portfolio_study import run_portfolio_study, validate_scope
from scripts.run_phase575_execution_realism import _load_candles, _parse_hour


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", required=True)
    parser.add_argument("--until", required=True)
    parser.add_argument("--manifest", default="state/research/phase572_v2_manifest.json")
    parser.add_argument("--report", required=True)
    parser.add_argument("--ohlcv-json")
    parser.add_argument("--capital", type=float, default=10000)
    parser.add_argument("--risk-per-trade", type=float, default=0.01)
    parser.add_argument("--max-total-risk", type=float, default=0.02)
    parser.add_argument("--max-gross-exposure", type=float, default=0.9)
    parser.add_argument("--max-drawdown", type=float, default=0.1)
    parser.add_argument("--fee-rate", type=float, default=0.001)
    parser.add_argument("--slippage-bps", type=float, default=2)
    parser.add_argument("--stop-extra-bps", type=float, default=3)
    parser.add_argument("--gap-extra-bps", type=float, default=5)
    parser.add_argument("--venue", choices=("spot", "futures"), default="spot")
    parser.add_argument("--funding-rate-per-8h", type=float, default=0)
    args = parser.parse_args()
    output = Path(args.report)
    manifest_path = Path(args.manifest)
    if not output.name.startswith("phase576_") or output.suffix != ".json":
        raise ValueError("report must be new phase576_*.json")
    sources = [manifest_path] + ([Path(args.ohlcv_json)] if args.ohlcv_json else [])
    if output.exists() or output.is_symlink() or any(
        output.resolve() == source.resolve() for source in sources
    ):
        raise FileExistsError("report must not overwrite any file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    since, until = _parse_hour(args.since), _parse_hour(args.until)
    validate_scope(manifest, since, until)
    portfolio = PortfolioConfig(
        initial_capital=args.capital, risk_per_trade=args.risk_per_trade,
        max_total_risk=args.max_total_risk, max_gross_exposure=args.max_gross_exposure,
        max_drawdown=args.max_drawdown,
    )
    execution = ExecutionRealismConfig(
        fee_rate=args.fee_rate, slippage_bps=args.slippage_bps,
        stop_extra_slippage_bps=args.stop_extra_bps, gap_extra_slippage_bps=args.gap_extra_bps,
        venue=args.venue, funding_rate_per_8h=args.funding_rate_per_8h,
    )
    if args.ohlcv_json:
        candles = _load_candles(Path(args.ohlcv_json))
        source = "explicit_offline_phase575_ohlcv_v1"
    else:
        candles = BinancePublicOHLCV().fetch_range("BTC/USDT", "1h", since_ms=since, until_ms=until)
        source = "binance_spot_public_historical_ohlcv"
    report = run_portfolio_study(candles, manifest, execution, portfolio, since, until, source)
    payload = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(payload + "\n")
    summary = {
        scenario: {
            name: {key: result[key] for key in (
                "final_equity_usdt", "return_fraction", "max_sampled_drawdown",
                "closed_trades", "circuit_breaker_latched", "rejected_entries",
            )}
            for name, result in pair.items()
        }
        for scenario, pair in report["scenarios"].items()
    }
    print(json.dumps({"report": str(output), "scenarios": summary, "promotion_allowed": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
