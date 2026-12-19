"""Bootstrap observer evidence without granting execution or retirement authority."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading import futures_handoff as handoff
from app.auto_trading.futures_fence import RECORD as INTENT
from app.auto_trading.futures_fence import account_exposure, digest
from app.auto_trading.futures_isolation import PREFIXES, credentials
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    lifecycle_lock,
    read_private_json,
    require_no_pending,
)
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding

RECORD = "futures-observer-bootstrap.json"
MAX_AGE_SECONDS = 300


def fresh(record: dict[str, Any], now: datetime) -> bool:
    stamp = datetime.fromisoformat(record["checked_at"])
    return stamp.tzinfo is not None and 0 <= (now - stamp).total_seconds() <= MAX_AGE_SECONDS


def run(root: Path, env: Mapping[str, str], command: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "observer_read_api_verified": False, "observer_read_only_verified": False,
        "account_identity_verified": False, "external_fence_verified": False,
        "exclusive_ownership_verified": False, "stop_authorized": False,
        "restart_authorized": False, "handoff_authorized": False, "submit_authorized": False,
        "order_sent": False, "signal_sent": False,
    }
    directory = root / "state" / "maintenance"
    if command not in {"bootstrap", "review"}:
        return result
    if any(value != "DISTINCT_CONFIGURED" for value in credentials(env).values()):
        return {**result, "reason": "CREDENTIAL_ISOLATION_UNVERIFIED"}
    try:
        legacy, observer = (
            BinanceFuturesTestnetBroker(env[p + "_API_KEY"], env[p + "_API_SECRET"])
            for p in PREFIXES[1:]
        )
        with lifecycle_lock(directory):
            require_no_pending(directory)
            if MaintenanceGate(directory).status() != "DRAIN":
                return {**result, "reason": "DRAIN_REQUIRED"}
            capture = handoff.load(directory, legacy)
            intent = read_private_json(directory, INTENT)
            identity = {key: capture[key] for key in ("boot_id", "reference", "binding")}
            if (
                capture["stage"] != "CAPTURED" or handoff.reference(root) != capture["reference"]
                or type(intent.get("schema_version")) is not int or intent["schema_version"] != 1
                or intent.get("stage") != "PREPARED" or intent.get("capture_digest") != digest(capture)
                or intent.get("identity_digest") != digest(identity)
            ):
                return {**result, "reason": "INTENT_MISMATCH"}
            binding = {
                "schema_version": 1, "capture_digest": digest(capture), "intent_digest": digest(intent),
                "observer_binding": credential_binding(observer),
            }
            if command == "review":
                record = read_private_json(directory, RECORD)
                if (
                    any(record.get(k) != v for k, v in binding.items())
                    or not fresh(record, datetime.now(UTC))
                ):
                    return {**result, "reason": "BOOTSTRAP_STALE_OR_CHANGED"}
            started = datetime.now(UTC)
            snapshots = [account_exposure(broker) for broker in (legacy, observer, observer, legacy)]
            if any(snapshot != (0, 0, 0) for snapshot in snapshots):
                return {**result, "reason": "ACCOUNT_EXPOSURE_OR_UNSTABLE"}
            if (
                handoff.load(directory, legacy) != capture
                or handoff.reference(root) != capture["reference"]
                or read_private_json(directory, INTENT) != intent
                or MaintenanceGate(directory).status() != "DRAIN"
                or not fresh({"checked_at": started.isoformat()}, datetime.now(UTC))
            ):
                return result
            if command == "bootstrap":
                atomic_json(directory, RECORD, {**binding, "checked_at": started.isoformat()})
            elif not fresh(record, datetime.now(UTC)):
                return {**result, "reason": "BOOTSTRAP_STALE_OR_CHANGED"}
            return {
                **result, "stage": "OBSERVER_BOOTSTRAPPED" if command == "bootstrap" else "OBSERVER_REVIEWED",
                "observer_read_api_verified": True, "observer_flat_observed": True,
                "reason": "DEMO_ACCOUNT_PERMISSION_AND_REVOCATION_AUTHORITY_UNAVAILABLE",
            }
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, ArithmeticError, RecursionError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("bootstrap", "review"))
    args = parser.parse_args()
    print(json.dumps(run(ROOT, os.environ, args.command), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
