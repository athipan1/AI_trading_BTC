"""Freeze once; accumulate and inspect prospective portfolio research."""
from __future__ import annotations

import argparse
import json
import logging
import time
from contextlib import closing
from pathlib import Path

from app.research.binance_public_ohlcv import BinancePublicOHLCV
from app.research.portfolio_forward import accumulate, freeze
from app.research.portfolio_oos_ledger import connect, heartbeat, snapshot
from scripts.run_phase573_fresh_oos import _exclusive_watcher_lock

LOGGER = logging.getLogger("phase577_portfolio_oos")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "once", "watch", "status"))
    parser.add_argument("--manifest", default="state/research/phase572_v2_manifest.json")
    parser.add_argument("--directory", default="state/research")
    parser.add_argument("--interval-seconds", type=int, default=300)
    args = parser.parse_args()
    if args.interval_seconds < 60:
        raise ValueError("interval must be at least 60 seconds")
    path = Path(args.directory) / "phase577_portfolio_oos.sqlite3"
    manifest_path = Path(args.manifest)
    if path.resolve() == manifest_path.resolve():
        raise ValueError("manifest and portfolio ledger must differ")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.mode == "status":
        status = snapshot(path)
        print(json.dumps(status, indent=2, allow_nan=False))
        return int(status["operational_state"] in {"INVALID", "MISSING", "ERROR", "STALE"})
    with _exclusive_watcher_lock(path):
        if args.mode == "freeze":
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            pin = freeze(path, manifest)
            print(json.dumps(pin, indent=2))
            return 0
        if not path.is_file():
            raise FileNotFoundError("freeze Phase 5.7.7 explicitly before starting")
        market = BinancePublicOHLCV()
        while True:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                count = accumulate(path, manifest, market)
                status = snapshot(path)
                LOGGER.info("Phase 5.7.7 appended_hours=%s state=%s", count, status["operational_state"])
                if args.mode == "once":
                    print(json.dumps(status, indent=2, allow_nan=False))
                    return 0
            except Exception:
                LOGGER.exception("Phase 5.7.7 rejected run; evidence not advanced")
                try:
                    with closing(connect(path)) as db, db:
                        heartbeat(db, "ERROR")
                except Exception:
                    LOGGER.exception("Unable to record Phase 5.7.7 error telemetry")
                if args.mode == "once":
                    return 1
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
