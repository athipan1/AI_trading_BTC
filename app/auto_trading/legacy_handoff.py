"""Read-only native handoff evidence. Never stops or starts a service."""

from __future__ import annotations

import argparse
import hmac
import json
import os
from decimal import InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import amount, rows
from app.auto_trading.historical_orphan_integrity import read_positions
from app.auto_trading.maintenance import ROOT
from app.auto_trading.runtime_adoption import ENGINES, native_identity
from app.auto_trading.writer_lease import RUNNERS, lease_status, owner_observed
from app.execution.binance_testnet import BinanceTestnetBroker
from app.notifications.cutover import bounded_read, process_start

PROCESSES = {
    **ENGINES,
    "spot-monitor": "scripts/monitor_binance_testnet_positions.py",
    "phase562-scheduler": "scripts/run_phase562_termux_scheduler.py",
    "trading-runtime": "-m",
}
RUNTIME_TAIL = (b"-m", b"uvicorn", b"app.api.main:app", b"--host", b"0.0.0.0", b"--port", b"8000")
SPOT_KEYS = ("BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_API_SECRET")
FUTURES_KEYS = ("BINANCE_FUTURES_TESTNET_API_KEY", "BINANCE_FUTURES_TESTNET_API_SECRET")


def credentials_match(raw: bytes, keys: tuple[str, str]) -> str:
    """Compare only the selected initial environment; never return any value/hash."""
    selected: dict[bytes, bytes] = {}
    wanted = {key.encode("ascii") for key in keys}
    for field in raw.split(b"\0"):
        name, sep, value = field.partition(b"=")
        if sep and name in wanted:
            if name in selected:
                return "UNVERIFIED"
            selected[name] = value.strip()
    expected = {key.encode("ascii"): os.fsencode(os.environ.get(key, "").strip()) for key in keys}
    if any(not expected[key] or not selected.get(key) for key in wanted):
        return "UNVERIFIED"
    return "MATCH" if all(hmac.compare_digest(selected[key], expected[key]) for key in wanted) else "MISMATCH"


def reference_observation(proc: Path, pid: int, start: str) -> str:
    """Compare a previously captured PID/start reference; not global termination proof."""
    if type(pid) is not int or not 1 < pid <= 2**31 - 1 or not start.isascii() or not start.isdigit():
        return "UNVERIFIED"
    try:
        current = process_start(bounded_read(proc / str(pid) / "stat", 4096)).decode("ascii")
        return "SAME_PROCESS_OBSERVED" if current == start else "PID_REUSED_OBSERVED"
    except FileNotFoundError:
        # On restricted kernels a missing /proc entry is not necessarily an absent PID.
        if proc != Path("/proc"):
            return "UNVERIFIED"
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return "PID_ABSENT_OBSERVED"
        except OSError:
            pass
        return "UNVERIFIED"
    except (OSError, ValueError, UnicodeError, OverflowError):
        return "UNVERIFIED"


def process_evidence(root: Path, proc: Path, name: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "identity": "UNVERIFIED", "pid": None, "start": None,
        "initial_credentials": "UNVERIFIED", "writer_lease_observed": False,
    }
    if name not in PROCESSES:
        return result

    def identify() -> tuple[int, str]:
        if name == "trading-runtime":
            return native_identity(root, proc, name, PROCESSES[name], expected_tail=RUNTIME_TAIL)
        return native_identity(root, proc, name, PROCESSES[name])

    try:
        pid, start = identify()
        result.update(identity="TRACKED_PROCESS_OBSERVED", pid=pid, start=start)
        if name in RUNNERS or name == "trading-runtime":
            keys = FUTURES_KEYS if name == "futures-short" else SPOT_KEYS
            try:
                result["initial_credentials"] = credentials_match(
                    bounded_read(proc / str(pid) / "environ"), keys,
                )
            except (OSError, ValueError, UnicodeError):
                pass
        if name in RUNNERS:
            result["writer_lease_observed"] = owner_observed(
                root / "state" / "trading-writers", name, pid, start,
            )
        if identify() != (pid, start):
            raise ValueError("identity changed")
        return result
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, OverflowError):
        return {
            "identity": "UNVERIFIED", "pid": None, "start": None,
            "initial_credentials": "UNVERIFIED", "writer_lease_observed": False,
        }


def validation_store_observation(root: Path) -> dict[str, Any]:
    """Default validation store only; absence is not proof that validation is disabled."""
    result: dict[str, Any] = {"scope": "DEFAULT_ONLY", "unresolved": None, "status": "UNVERIFIED"}
    try:
        records = read_positions(root / "state" / "phase41-validation-positions.json")
        if any(
            not isinstance(row, dict) or row.get("status") not in ("OPEN", "TP_HIT", "SL_HIT", "CLOSED")
            for row in records
        ):
            return result
        result.update(
            status="OBSERVED",
            unresolved=sum(row["status"] in ("OPEN", "TP_HIT", "SL_HIT") for row in records),
        )
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        pass
    return result


def inventory_review(spot: BinanceTestnetBroker | None) -> dict[str, Any]:
    """Signed GET only. Quantifies holdings, never labels them dust or sells them."""
    result: dict[str, Any] = {"status": "UNVERIFIED", "btc_free": None, "btc_locked": None}
    if spot is None:
        return result
    try:
        value = spot._request("GET", "/api/v3/account", signed=True)
        if not isinstance(value, dict):
            return result
        btc = [row for row in rows(value.get("balances")) if row.get("asset") == "BTC"]
        if len(btc) != 1:
            return result
        free, locked = amount(btc[0].get("free")), amount(btc[0].get("locked"))
        if free < 0 or locked < 0:
            return result
        result.update(
            status="LOCKED_BTC" if locked else "FREE_BTC" if free else "NONE",
            btc_free=str(free), btc_locked=str(locked),
        )
    except (OSError, ValueError, TypeError, RuntimeError, InvalidOperation, RecursionError):
        pass
    return result


def handoff_observation(root: Path, proc: Path) -> dict[str, Any]:
    directory = root / "state" / "trading-writers"
    processes = {name: process_evidence(root, proc, name) for name in PROCESSES}
    return {
        "processes": processes,
        "market_leases": {name: lease_status(name, directory) for name in ("spot", "futures")},
        "validation_store": validation_store_observation(root),
        "all_trading_writers_verified": False,
        "account_identity_verified": False,
        "termination_verified": False,
        "stop_authorized": False,
        "restart_authorized": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "reference"))
    parser.add_argument("--pid", type=int)
    parser.add_argument("--start")
    args = parser.parse_args()
    if args.command == "reference":
        if args.pid is None or args.start is None:
            parser.error("reference requires --pid and --start from a prior observation")
        result = {
            "reference_observation": reference_observation(Path("/proc"), args.pid, args.start),
            "termination_verified": False, "restart_authorized": False,
        }
    else:
        result = handoff_observation(ROOT, Path("/proc"))
    print(json.dumps(result, sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
