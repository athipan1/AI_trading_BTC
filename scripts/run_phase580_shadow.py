"""Offline smoke test, explicit shadow authorization, and observation-only runtime."""
from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

from app.models import Candle
from app.research.binance_public_ohlcv import BinancePublicOHLCV
from app.research.candidate_v2 import POLICIES
from app.research.portfolio_oos_ledger import HOUR_MS
from app.research.shadow_engine import WINDOW, compare
from app.research.shadow_journal import NAME, authorize, collect, snapshot
from scripts.run_phase573_fresh_oos import _exclusive_watcher_lock

LOGGER = logging.getLogger("phase580_shadow")


def demo() -> dict:
    bars = [
        Candle(timestamp_ms=i * HOUR_MS, open=100+i/10, close=100+i/10,
               low=99+i/10, high=101+i/10, volume=1)
        for i in range(WINDOW)
    ]
    return {
        "mode": "SYNTHETIC_OFFLINE_DEMO_NOT_EVIDENCE",
        **compare(bars, POLICIES[1], closed_until_ms=WINDOW * HOUR_MS),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("demo", "status", "authorize", "once", "watch"))
    parser.add_argument("--directory", default="state/research")
    parser.add_argument("--acknowledge", default="")
    parser.add_argument("--interval-seconds", type=int, default=300)
    args = parser.parse_args()
    if args.interval_seconds < 60:
        parser.error("interval must be >=60")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ledger = Path(args.directory) / "phase577_portfolio_oos.sqlite3"
    if args.mode == "demo":
        print(json.dumps(demo(), indent=2, allow_nan=False))
        return 0
    if args.mode == "status":
        print(json.dumps(snapshot(ledger), indent=2, allow_nan=False))
        return 0
    with _exclusive_watcher_lock(ledger.with_name(NAME)):
        if args.mode == "authorize":
            print(json.dumps(authorize(ledger, args.acknowledge), indent=2))
            return 0
        state = snapshot(ledger)
        if state["state"] in {"LOCKED", "INVALID"}:
            LOGGER.error("Shadow runtime unavailable: %s", state["reason"])
            return 1
        market = BinancePublicOHLCV()
        while True:
            try:
                count = collect(ledger, market)
                LOGGER.info("Phase 5.8.0 appended=%s", count)
                if args.mode == "once":
                    print(json.dumps(snapshot(ledger), indent=2, allow_nan=False))
                    return 0
            except PermissionError:
                LOGGER.exception("Shadow authorization no longer valid; stopping")
                return 1
            except Exception:
                LOGGER.exception("Observation rejected; no backfill")
                if args.mode == "once":
                    return 1
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
