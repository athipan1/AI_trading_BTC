"""Register the gate once, inspect it, or monitor milestones via optional LINE."""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from app.notifications.discord_webhook import select_notifier
from app.notifications.line_messaging import LineMessagingNotifier
from app.research.portfolio_promotion_gate import register, snapshot
from scripts.run_phase574_monitor import _atomic_json, _monitor_lock, _read_state

LOGGER = logging.getLogger("phase578_portfolio_gate")


def milestone_keys(report: dict[str, Any]) -> list[str]:
    if report["state"] not in {"WAITING", "REJECTED", "ELIGIBLE_FOR_SHADOW_REVIEW"}:
        return []
    hours = report["observed_hours"]
    trades = report["metrics"]["candidate_v2"]["closed_trades"]
    result = [f"days_{days}" for days in (30, 90, 180) if hours >= days * 24]
    result.extend(f"trades_{count}" for count in (25, 50, 100) if trades >= count)
    if report["state"] != "WAITING":
        result.append("final_" + report["state"])
    return result


def notify(ledger: Path, report: dict[str, Any]) -> None:
    keys = milestone_keys(report)
    if not keys:
        return
    path = ledger.with_name("phase578_line_state.json")
    previous = _read_state(path) or {
        "registration_hash": report["registration_hash"], "sent": [],
    }
    if previous["registration_hash"] != report["registration_hash"]:
        raise ValueError("foreign gate notification state")
    pending = [key for key in keys if key not in previous["sent"]]
    if not pending:
        return
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target = os.environ.get("LINE_TARGET_ID", "").strip()
    notifier = select_notifier(
        lambda: LineMessagingNotifier(token, target) if token and target else None
    )
    if notifier is None:
        LOGGER.warning("Notification unavailable; milestones not acknowledged")
        return
    notifier.send_text("\n".join([
        "AI Trading BTC | Phase 5.7.8 Portfolio Gate",
        f"Milestones: {', '.join(pending)}",
        f"Gate: {report['state']}",
        f"Observed hours: {report['observed_hours']} / {report['required_hours']}",
        f"V2 closed: {report['metrics']['candidate_v2']['closed_trades']}",
        "Research only; no orders or automatic promotion",
    ]))
    _atomic_json(path, {**previous, "sent": sorted(set(previous["sent"] + pending))})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("register", "status", "watch"))
    parser.add_argument("--directory", default="state/research")
    parser.add_argument("--interval-seconds", type=int, default=300)
    parser.add_argument("--line-alerts", action="store_true")
    args = parser.parse_args()
    if args.interval_seconds < 60 or (args.line_alerts and args.mode != "watch"):
        parser.error("interval >=60; LINE alerts only in watch mode")
    ledger = Path(args.directory) / "phase577_portfolio_oos.sqlite3"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.mode == "register":
        print(json.dumps(register(ledger), indent=2))
        return 0
    if args.mode == "status":
        result = snapshot(ledger)
        print(json.dumps(result, indent=2, allow_nan=False))
        return int(result["state"] in {"BLOCKED", "NOT_REGISTERED"})
    with _monitor_lock(ledger.with_name("phase578_gate_monitor")):
        while True:
            try:
                report = snapshot(ledger)
                LOGGER.info("Phase 5.7.8 gate=%s reason=%s", report["state"], report["reason"])
                if args.line_alerts:
                    notify(ledger, report)
            except Exception:
                LOGGER.exception("Phase 5.7.8 monitor iteration failed")
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
