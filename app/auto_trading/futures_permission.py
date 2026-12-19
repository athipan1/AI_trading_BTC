"""Operator evidence workflow; attestations never grant execution authority."""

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
from app.auto_trading.futures_observer import RECORD as BOOTSTRAP
from app.auto_trading.futures_observer import fresh
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    lifecycle_lock,
    read_private_json,
    require_no_pending,
)
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding

RECORD = "futures-permission-review.json"
CONFIRM = "I_REVIEWED_DEMO_ACCOUNT_AND_PERMISSIONS"
REPORT = "I_REPORT_LEGACY_CREDENTIAL_CHANGE"


def transition(command: str, stage: str, confirmation: str) -> str:
    if command == "prepare" and stage == "NONE" and confirmation == CONFIRM:
        return "OPERATOR_REVIEW_RECORDED"
    if command == "report" and stage == "OPERATOR_REVIEW_RECORDED" and confirmation == REPORT:
        return "OPERATOR_CHANGE_REPORTED"
    raise ValueError("invalid transition")


def run(root: Path, env: Mapping[str, str], command: str, confirmation: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "account_identity_verified": False, "observer_read_only_verified": False,
        "external_fence_verified": False, "exclusive_ownership_verified": False,
        "revocation_verified": False, "revocation_authorized": False,
        "stop_authorized": False, "restart_authorized": False,
        "handoff_authorized": False, "submit_authorized": False,
        "order_sent": False, "signal_sent": False,
    }
    directory = root / "state" / "maintenance"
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
                return result
            capture = handoff.load(directory, legacy)
            intent = read_private_json(directory, INTENT)
            bootstrap = read_private_json(directory, BOOTSTRAP)
            binding = {
                "schema_version": 1, "capture_digest": digest(capture),
                "intent_digest": digest(intent), "observer_binding": credential_binding(observer),
            }
            identity = {key: capture[key] for key in ("boot_id", "reference", "binding")}
            if (
                capture["stage"] != "CAPTURED" or handoff.reference(root) != capture["reference"]
                or type(intent.get("schema_version")) is not int or intent["schema_version"] != 1
                or intent.get("stage") != "PREPARED"
                or intent.get("capture_digest") != digest(capture)
                or intent.get("identity_digest") != digest(identity)
                or type(bootstrap.get("schema_version")) is not int
                or any(bootstrap.get(k) != v for k, v in binding.items())
            ):
                return result
            if command == "prepare":
                try:
                    (directory / RECORD).lstat()
                except FileNotFoundError:
                    pass
                else:
                    return {**result, "reason": "REVIEW_ALREADY_EXISTS"}
                if not fresh(bootstrap, datetime.now(UTC)):
                    return {**result, "reason": "BOOTSTRAP_STALE"}
                stage = transition(command, "NONE", confirmation)
                if account_exposure(legacy) != (0, 0, 0):
                    return result
                record = {**binding, "prepared_at": datetime.now(UTC).isoformat()}
            else:
                record = read_private_json(directory, RECORD)
                if type(record.get("schema_version")) is not int:
                    return result
                if any(record.get(k) != v for k, v in binding.items()):
                    return result
                if record.get("stage") not in {"OPERATOR_REVIEW_RECORDED", "OPERATOR_CHANGE_REPORTED"}:
                    return result
                stage = record["stage"] if command == "review" else transition(
                    command, record["stage"], confirmation,
                )
                if command not in {"review", "report"}:
                    return result
            started = datetime.now(UTC)
            if any(account_exposure(observer) != (0, 0, 0) for _ in range(2)):
                return {**result, "reason": "OBSERVER_EXPOSURE_OR_UNSTABLE"}
            if command == "prepare" and account_exposure(legacy) != (0, 0, 0):
                return result
            if (
                handoff.load(directory, legacy) != capture
                or handoff.reference(root) != capture["reference"]
                or read_private_json(directory, INTENT) != intent
                or read_private_json(directory, BOOTSTRAP) != bootstrap
                or MaintenanceGate(directory).status() != "DRAIN"
                or not fresh({"checked_at": started.isoformat()}, datetime.now(UTC))
            ):
                return result
            if command == "prepare" and not fresh(bootstrap, datetime.now(UTC)):
                return result
            if command != "review":
                atomic_json(directory, RECORD, {
                    **record, "stage": stage, "checked_at": started.isoformat(),
                })
            return {
                **result, "stage": stage, "observer_flat_observed": True,
                "observer_read_api_verified": True,
                "reason": "OPERATOR_REPORT_IS_NOT_EXCHANGE_AUTHORITY",
            }
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, ArithmeticError, RecursionError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "report", "review"))
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    print(json.dumps(run(ROOT, os.environ, args.command, args.confirm), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
