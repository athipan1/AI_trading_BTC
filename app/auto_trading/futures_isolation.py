"""Credential separation and cooperative launch inhibition; no exchange mutations."""

from __future__ import annotations

import argparse
import hmac
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from app.auto_trading.futures_fence import RECORD, account_exposure
from app.auto_trading.maintenance import GATE_DIR, MaintenanceGate
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker

PREFIXES = (
    "BINANCE_TESTNET", "BINANCE_FUTURES_TESTNET", "BINANCE_FUTURES_OBSERVER",
)


def launch_allowed(directory: Path) -> bool:
    """Existing retirement intent inhibits new managed launches, even if malformed."""
    try:
        with MaintenanceGate(directory)._lock():
            try:
                (directory / RECORD).lstat()
            except FileNotFoundError:
                return True
            return False
    except (OSError, ValueError):
        return False


def credentials(env: Mapping[str, str]) -> dict[str, str]:
    pairs = [(env.get(p + "_API_KEY", ""), env.get(p + "_API_SECRET", "")) for p in PREFIXES]

    def compare(left: int, right: int) -> str:
        a, b = pairs[left], pairs[right]
        if not all((*a, *b)):
            return "UNVERIFIED"
        if any(hmac.compare_digest(x.encode(), y.encode()) for x, y in zip(a, b, strict=True)):
            return "SHARED_COMPONENT"
        return "DISTINCT_CONFIGURED"

    return {
        "spot_futures": compare(0, 1),
        "spot_observer": compare(0, 2),
        "futures_observer": compare(1, 2),
    }


def inspect(directory: Path, env: Mapping[str, str], *, probe: bool = False) -> dict[str, Any]:
    isolation = credentials(env)
    result: dict[str, Any] = {
        **isolation, "managed_launch_allowed": launch_allowed(directory),
        "observer_read_api_verified": False, "observer_flat_observed": False,
        "observer_read_only_verified": False, "account_identity_verified": False,
        "external_fence_verified": False, "exclusive_ownership_verified": False,
        "stop_authorized": False, "restart_authorized": False, "submit_authorized": False,
        "signal_sent": False, "order_sent": False,
        "stage": "OPERATOR_REVIEW_REQUIRED",
    }
    if not probe:
        return result
    if any(value != "DISTINCT_CONFIGURED" for value in isolation.values()):
        return {**result, "reason": "CREDENTIAL_ISOLATION_UNVERIFIED"}
    try:
        broker = BinanceFuturesTestnetBroker(
            env[PREFIXES[2] + "_API_KEY"], env[PREFIXES[2] + "_API_SECRET"],
        )
        first = account_exposure(broker)
        second = account_exposure(broker)
        return {
            **result, "observer_read_api_verified": True,
            "observer_flat_observed": first == second == (0, 0, 0),
            "reason": "ACCOUNT_AND_PERMISSION_AUTHORITY_UNVERIFIED",
        }
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, ArithmeticError):
        return {**result, "reason": "OBSERVER_READ_UNVERIFIED"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "probe"))
    args = parser.parse_args()
    print(json.dumps(inspect(GATE_DIR, os.environ, probe=args.command == "probe"), sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
