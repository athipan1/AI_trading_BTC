"""Durable futures-only handoff preparation; never stop, launch or resume writers."""

from __future__ import annotations

import argparse
import hmac
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers
from app.auto_trading.futures_flat_acceptance import inspect
from app.auto_trading.legacy_handoff import process_evidence
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    boot_identity,
    default_invocation,
    lifecycle_lock,
    offline_blockers,
    read_private_json,
    require_no_pending,
    valid_reference,
)
from app.auto_trading.writer_lease import writer_lease
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding

RECORD = "futures-handoff-preparation.json"
NAME = "futures-short"


def reference(root: Path) -> dict[str, Any]:
    row = process_evidence(root, Path("/proc"), NAME)
    if (
        not valid_reference(row) or row.get("identity") != "TRACKED_PROCESS_OBSERVED"
        or row.get("initial_credentials") != "MATCH"
        or not default_invocation(root, NAME, row["pid"])
    ):
        raise ValueError("legacy identity unverified")
    return {"pid": row["pid"], "start": row["start"]}


def load(directory: Path, broker: BinanceFuturesTestnetBroker) -> dict[str, Any]:
    row = read_private_json(directory, RECORD)
    if (
        type(row.get("schema_version")) is not int or row["schema_version"] != 1
        or row.get("boot_id") != boot_identity()
        or row.get("stage") not in ("CAPTURED", "OFFLINE_OBSERVED")
        or not valid_reference(row.get("reference"))
        or not isinstance(row.get("binding"), str)
        or not hmac.compare_digest(row["binding"], credential_binding(broker))
    ):
        raise ValueError("invalid capture")
    stamp = datetime.fromisoformat(row["captured_at"])
    if not 0 <= (datetime.now(UTC) - stamp).total_seconds() <= 86400:
        raise ValueError("stale capture")
    return row


def run(root: Path, broker: BinanceFuturesTestnetBroker | None, command: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "exclusive_ownership_verified": False, "account_identity_verified": False,
        "stop_authorized": False, "restart_authorized": False, "handoff_authorized": False,
        "submit_authorized": False,
    }
    directory = root / "state" / "maintenance"
    try:
        if broker is None or command not in ("capture", "review"):
            return result
        with lifecycle_lock(directory):
            require_no_pending(directory)
            if MaintenanceGate(directory).status() != "DRAIN":
                return {**result, "reason": "DRAIN_REQUIRED"}
            if command == "capture":
                try:
                    (directory / RECORD).lstat()
                except FileNotFoundError:
                    pass
                else:
                    return {**result, "reason": "CAPTURE_ALREADY_EXISTS"}
                ref = reference(root)
                binding = credential_binding(broker)
                if inspect(root, broker)["flat_observed"] is not True or reference(root) != ref:
                    return {**result, "reason": "FLAT_OR_IDENTITY_CHANGED"}
                if binding != credential_binding(broker):
                    return result
                atomic_json(directory, RECORD, {
                    "schema_version": 1, "stage": "CAPTURED", "boot_id": boot_identity(),
                    "captured_at": datetime.now(UTC).isoformat(), "reference": ref, "binding": binding,
                })
                return {**result, "stage": "CAPTURED", "reason": "OFFLINE_BOUNDARY_REQUIRED"}
            row = load(directory, broker)
            refs = {NAME: row["reference"]}
            if offline_blockers(root, refs):
                return {**result, "reason": "CAPTURED_WRITER_NOT_PROVEN_ABSENT"}
            writers = root / "state" / "trading-writers"
            with writer_lease(NAME, directory=writers) as runner:
                if not runner:
                    return {**result, "reason": "RUNNER_BUSY"}
                with writer_lease("futures", directory=writers) as market:
                    if not market:
                        return {**result, "reason": "MARKET_BUSY"}
                    if inspect(root, broker)["flat_observed"] is not True or offline_blockers(root, refs):
                        return {**result, "reason": "OFFLINE_OR_FLAT_CHANGED"}
                    if load(directory, broker) != row:
                        return result
                    atomic_json(directory, RECORD, {**row, "stage": "OFFLINE_OBSERVED"})
                    return {
                        **result, "stage": "OFFLINE_OBSERVED",
                        "reason": "EXTERNAL_WRITER_BOUNDARY_UNVERIFIED",
                        "cooperative_leases_observed": True,
                    }
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, RecursionError, OverflowError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "review"))
    args = parser.parse_args()
    _, broker = configured_brokers()
    print(json.dumps(run(ROOT, broker, args.command), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
