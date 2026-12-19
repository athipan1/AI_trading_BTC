"""Observer-only gateway protocol; deploy behind an independent OS boundary."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from app.auto_trading.futures_fence import account_exposure
from app.auto_trading.futures_isolation import PREFIXES
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker

MAX_REQUEST = 256


def dispatch(raw: bytes, broker: BinanceFuturesTestnetBroker) -> dict[str, Any]:
    result: dict[str, Any] = {
        "stage": "BLOCKED", "external_fence_verified": False,
        "credential_containment_verified": False, "observer_read_only_verified": False,
        "submit_authorized": False, "restart_authorized": False,
        "stop_authorized": False, "handoff_authorized": False,
        "order_sent": False,
    }
    # Exact wire format avoids duplicate keys, extra fields and arbitrary paths.
    if raw != b'{"operation":"exposure"}':
        return {**result, "reason": "OPERATION_DENIED"}
    try:
        positions, orders, algo = account_exposure(broker)
        return {
            **result, "stage": "EXPOSURE_OBSERVED",
            "positions": positions, "open_orders": orders, "algo_orders": algo,
            "reason": "OS_BOUNDARY_AND_LEGACY_FENCE_UNVERIFIED",
        }
    except Exception:
        # Never forward broker errors, headers, URLs or credentials to clients.
        return {**result, "reason": "READ_FAILED"}


def observer_broker(env: Mapping[str, str]) -> BinanceFuturesTestnetBroker:
    prefix = PREFIXES[2]
    key, secret = (env.get(prefix + suffix, "") for suffix in ("_API_KEY", "_API_SECRET"))
    if not key or not secret:
        raise ValueError("observer credentials required")
    for other in PREFIXES[:2]:
        if any(env.get(other + suffix) for suffix in ("_API_KEY", "_API_SECRET")):
            raise ValueError("mixed credential environment")
    return BinanceFuturesTestnetBroker(key, secret)


def main() -> int:
    # One request per process; no listener or arbitrary command execution.
    raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
    try:
        result = dispatch(raw, observer_broker(os.environ))
    except Exception:
        result = {"stage": "BLOCKED", "reason": "OBSERVER_ENVIRONMENT_INVALID"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["stage"] == "EXPOSURE_OBSERVED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
