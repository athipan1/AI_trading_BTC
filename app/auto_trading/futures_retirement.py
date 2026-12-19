"""Renew legacy capture and probe retirement identity without sending a stop signal."""

from __future__ import annotations

import argparse
import hmac
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading import futures_handoff as handoff
from app.auto_trading import pidfd
from app.auto_trading.exchange_readiness import configured_brokers
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    boot_identity,
    lifecycle_lock,
    read_private_json,
    require_no_pending,
    valid_reference,
)
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding


def renew(root: Path, broker: BinanceFuturesTestnetBroker) -> None:
    directory = root / "state" / "maintenance"
    row = read_private_json(directory, handoff.RECORD)
    if (
        type(row.get("schema_version")) is not int or row["schema_version"] != 1
        or row.get("stage") != "CAPTURED" or row.get("boot_id") != boot_identity()
        or not valid_reference(row.get("reference"))
        or not isinstance(row.get("binding"), str)
        or not hmac.compare_digest(row["binding"], credential_binding(broker))
    ):
        raise ValueError("capture identity mismatch")
    stamp = datetime.fromisoformat(row["captured_at"])
    if stamp.tzinfo is None or stamp > datetime.now(UTC):
        raise ValueError("invalid capture time")
    ref = row["reference"]
    if handoff.reference(root) != ref or handoff.inspect(root, broker)["flat_observed"] is not True:
        raise ValueError("identity or flat state changed")
    if (
        handoff.reference(root) != ref or boot_identity() != row["boot_id"]
        or not hmac.compare_digest(row["binding"], credential_binding(broker))
        or read_private_json(directory, handoff.RECORD) != row
        or MaintenanceGate(directory).status() != "DRAIN"
    ):
        raise ValueError("capture changed")
    # Preserve the original capture timestamp across repeated renewals.
    original = row.get("original_captured_at", row["captured_at"])
    original_stamp = datetime.fromisoformat(original)
    if original_stamp.tzinfo is None or original_stamp > stamp:
        raise ValueError("invalid original timestamp")
    atomic_json(directory, handoff.RECORD, {
        **row, "original_captured_at": original, "captured_at": datetime.now(UTC).isoformat(),
    })


def run(root: Path, broker: BinanceFuturesTestnetBroker | None, command: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "external_fence_verified": False, "account_identity_verified": False,
        "exclusive_ownership_verified": False, "stop_authorized": False,
        "restart_authorized": False, "submit_authorized": False,
        "handoff_authorized": False, "signal_sent": False,
    }
    directory = root / "state" / "maintenance"
    try:
        if broker is None or command not in {"renew", "review"}:
            return result
        with lifecycle_lock(directory):
            require_no_pending(directory)
            if MaintenanceGate(directory).status() != "DRAIN":
                return {**result, "reason": "DRAIN_REQUIRED"}
            if command == "renew":
                renew(root, broker)
                return {**result, "stage": "CAPTURE_RENEWED", "reason": "EXTERNAL_FENCE_REQUIRED"}
            row = handoff.load(directory, broker)
            if row["stage"] != "CAPTURED" or handoff.reference(root) != row["reference"]:
                return {**result, "reason": "LEGACY_IDENTITY_CHANGED"}
            probe = pidfd.probe()
            if probe.get("status") != "PASS":
                return {**result, "reason": "PIDFD_UNAVAILABLE"}
            backend = pidfd.backend()
            if backend.name != probe.get("backend"):
                return result
            fd = backend.open(row["reference"]["pid"], 0)
            try:
                if (
                    handoff.reference(root) != row["reference"]
                    or handoff.inspect(root, broker)["flat_observed"] is not True
                    or handoff.reference(root) != row["reference"]
                    or handoff.load(directory, broker) != row
                ):
                    return {**result, "reason": "IDENTITY_OR_FLAT_CHANGED"}
                # No signal, including signal zero, is sent to the legacy process.
                return {
                    **result, "stage": "RETIREMENT_REVIEW_REQUIRED",
                    "reason": "EXTERNAL_FENCE_REQUIRED", "pidfd_open_observed": True,
                }
            finally:
                os.close(fd)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError,
            RecursionError, NotImplementedError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("renew", "review"))
    args = parser.parse_args()
    _, broker = configured_brokers()
    print(json.dumps(run(ROOT, broker, args.command), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
