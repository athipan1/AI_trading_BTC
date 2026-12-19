"""Demo-only account-wide exposure review and durable retirement preparation."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from decimal import InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading import futures_handoff as handoff
from app.auto_trading.exchange_readiness import amount, configured_brokers, rows
from app.auto_trading.maintenance import ROOT, MaintenanceGate
from app.auto_trading.offline_handoff import (
    atomic_json,
    lifecycle_lock,
    read_private_json,
    require_no_pending,
)
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.futures_algo_contract import credential_binding

RECORD = "futures-retirement-intent.json"


def account_exposure(broker: BinanceFuturesTestnetBroker) -> tuple[int, int, int]:
    credential_binding(broker)
    positions = rows(broker._request("GET", "/fapi/v3/positionRisk", signed=True))
    seen = set()
    active = 0
    for row in positions:
        symbol, side = row.get("symbol"), row.get("positionSide")
        if not isinstance(symbol, str) or not symbol or side not in ("BOTH", "LONG", "SHORT"):
            raise ValueError("invalid position identity")
        if (symbol, side) in seen:
            raise ValueError("duplicate position")
        seen.add((symbol, side))
        active += int(amount(row.get("positionAmt")) != 0)
    counts = []
    for path, field in (("/fapi/v1/openOrders", "orderId"), ("/fapi/v1/openAlgoOrders", "algoId")):
        orders = rows(broker._request("GET", path, signed=True))
        for row in orders:
            if not isinstance(row.get("symbol"), str) or not row["symbol"]:
                raise ValueError("invalid order symbol")
            if type(row.get(field)) is not int or row[field] <= 0:
                raise ValueError("invalid order ID")
        counts.append(len(orders))
    return active, counts[0], counts[1]


def digest(row: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def run(root: Path, broker: BinanceFuturesTestnetBroker | None, command: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "reason": "EVIDENCE_UNVERIFIED",
        "external_fence_verified": False, "account_identity_verified": False,
        "exclusive_ownership_verified": False, "stop_authorized": False,
        "restart_authorized": False, "submit_authorized": False,
        "handoff_authorized": False, "signal_sent": False, "order_sent": False,
    }
    directory = root / "state" / "maintenance"
    try:
        if broker is None or command not in {"prepare", "review"}:
            return result
        with lifecycle_lock(directory):
            require_no_pending(directory)
            if MaintenanceGate(directory).status() != "DRAIN":
                return result
            capture = handoff.load(directory, broker)
            if capture["stage"] != "CAPTURED" or handoff.reference(root) != capture["reference"]:
                return result
            identity = {key: capture[key] for key in ("boot_id", "reference", "binding")}
            if command == "review":
                record = read_private_json(directory, RECORD)
                if (
                    type(record.get("schema_version")) is not int or record["schema_version"] != 1
                    or record.get("stage") != "PREPARED"
                    or record.get("identity_digest") != digest(identity)
                    or record.get("capture_digest") != digest(capture)
                ):
                    return {**result, "reason": "INTENT_MISMATCH"}
            else:
                try:
                    (directory / RECORD).lstat()
                except FileNotFoundError:
                    pass
                else:
                    return {**result, "reason": "INTENT_ALREADY_EXISTS"}
            first = account_exposure(broker)
            local = handoff.inspect(root, broker)
            second = account_exposure(broker)
            if first != second or any(first) or local["flat_observed"] is not True:
                return {**result, "reason": "ACCOUNT_EXPOSURE_OR_UNSTABLE"}
            if (
                handoff.reference(root) != capture["reference"]
                or handoff.load(directory, broker) != capture
                or MaintenanceGate(directory).status() != "DRAIN"
            ):
                return result
            if command == "prepare":
                atomic_json(directory, RECORD, {
                    "schema_version": 1, "stage": "PREPARED",
                    "identity_digest": digest(identity), "capture_digest": digest(capture),
                    "prepared_at": datetime.now(UTC).isoformat(),
                })
            return {
                **result, "stage": "INTENT_PREPARED" if command == "prepare" else "INTENT_REVIEW_REQUIRED",
                "reason": "DEMO_PERMISSION_AUTHORITY_UNVERIFIED",
                "account_wide_flat_observed": True,
            }
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, InvalidOperation, RecursionError):
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "review"))
    args = parser.parse_args()
    _, broker = configured_brokers()
    print(json.dumps(run(ROOT, broker, args.command), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
