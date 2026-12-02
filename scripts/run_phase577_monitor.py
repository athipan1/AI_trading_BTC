"""Independent read-only portfolio OOS status and optional LINE transitions."""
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
from app.research.candidate_v2_alerts import CandidateV2AlertPolicy
from app.research.portfolio_oos_ledger import snapshot
from scripts.run_phase574_monitor import _atomic_json, _monitor_lock, _read_state

LOGGER = logging.getLogger("phase577_monitor")


def alert_health(status: dict[str, Any]) -> dict[str, Any]:
    state = status["operational_state"]
    halted = [
        name for name, account in status.get("accounts", {}).items()
        if account.get("circuit_breaker_latched") is True
    ]
    if state not in {"WAITING", "HEALTHY", "HORIZON_COMPLETE"}:
        level = "CRITICAL"
    elif halted:
        level = "WARNING"
    else:
        level = "WAITING" if state == "WAITING" else "HEALTHY"
    return {"operational_state": level, "source_state": state, "halted": halted}


def monitor_once(path: Path, *, line_alerts: bool = False) -> dict[str, Any]:
    status = snapshot(path)
    if not line_alerts:
        return status
    alert_path = path.with_name("phase577_line_alert_state.json")
    previous = _read_state(alert_path)
    health = alert_health(status)
    kind, next_state = CandidateV2AlertPolicy.decision(health, previous)
    if kind is not None:
        token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
        target = os.environ.get("LINE_TARGET_ID", "").strip()
        notifier = select_notifier(
            lambda: LineMessagingNotifier(token, target) if token and target else None
        )
        if notifier is None:
            LOGGER.warning("Phase 5.7.7 notification unavailable; no notification acknowledged")
            return status
        message = "\n".join([
            "AI Trading BTC | Phase 5.7.7 Portfolio Research",
            f"Monitoring: {kind} / {health['source_state']}",
            "Research simulation ONLY; no execution or promotion",
            f"Observed hours: {status.get('observed_hours', 'unknown')}",
            f"Latched breakers: {', '.join(health['halted']) or 'none'}",
        ])
        notifier.send_text(message)
    if next_state != previous:
        _atomic_json(alert_path, next_state)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default="state/research")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--line-alerts", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=300)
    args = parser.parse_args()
    if args.interval_seconds < 60:
        raise ValueError("interval must be at least 60 seconds")
    path = Path(args.directory) / "phase577_portfolio_oos.sqlite3"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with _monitor_lock(path.with_name("phase577_monitor")):
        while True:
            try:
                status = monitor_once(path, line_alerts=args.line_alerts)
                LOGGER.info("Phase 5.7.7 portfolio health: %s", status["operational_state"])
                if not args.watch:
                    print(json.dumps(status, indent=2))
                    return int(alert_health(status)["operational_state"] == "CRITICAL")
            except Exception:
                LOGGER.exception("Phase 5.7.7 monitor iteration failed")
                if not args.watch:
                    return 1
            try:
                time.sleep(args.interval_seconds)
            except KeyboardInterrupt:
                return 0


if __name__ == "__main__":
    raise SystemExit(main())
