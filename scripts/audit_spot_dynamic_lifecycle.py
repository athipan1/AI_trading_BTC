"""Read-only audit of legacy dynamic-exit level hits; no recovery or order submission."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from app.execution.binance_testnet import BinanceTestnetBroker
from app.monitoring.position_store import PositionStore
from app.monitoring.spot_orphan_recovery import SpotOrphanAuditService


def audit_positions(
    store: PositionStore, service: SpotOrphanAuditService,
) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    for position in store.load():
        if (
            position.get("exit_mode") != "close_below_ema50"
            or position.get("status") not in {"SL_HIT", "TP_HIT"}
        ):
            continue
        order_id = str(position["order_id"])
        report = {
            "order_id": order_id,
            "strategy_id": position.get("strategy_id"),
            "position_status": position["status"],
            "reconciliation_status": position.get("reconciliation_status"),
            "state": "MANUAL_RECONCILIATION_REQUIRED",
            "mutation_performed": False,
            "order_sent": False,
        }
        try:
            evidence = service.audit(order_id=order_id)["evidence"]
            report["evidence"] = evidence
            report["audit_complete"] = True
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
            # Do not print arbitrary API response messages or credentials.
            report["audit_complete"] = False
            report["error_type"] = type(exc).__name__
        reports.append(report)
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--position-store", default="state/binance-testnet-positions.json")
    args = parser.parse_args()
    path = Path(args.position_store)
    if not path.is_file():
        print("POSITION_STORE_MISSING")
        return 1
    try:
        store = PositionStore(path)
        broker = BinanceTestnetBroker(
            os.environ.get("BINANCE_TESTNET_API_KEY", ""),
            os.environ.get("BINANCE_TESTNET_API_SECRET", ""),
        )
        service = SpotOrphanAuditService(broker=broker, position_store=store)
        reports = audit_positions(store, service)
        print(json.dumps({
            "read_only": True, "order_sent": False, "mutation_performed": False,
            "positions": reports,
        }, indent=2, sort_keys=True))
        return 0 if all(report["audit_complete"] for report in reports) else 1
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        print("AUDIT_FAILED:", type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
