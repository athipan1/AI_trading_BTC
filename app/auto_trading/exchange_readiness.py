"""Operator-initiated, read-only BTC Testnet evidence; never authorizes a restart."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import GATE_DIR, ROOT, MaintenanceGate, local_state
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.execution.binance_testnet import BinanceTestnetBroker
from app.integrations.hermes3d.runtime_operations import private_directory, private_read

EVIDENCE = "exchange-readiness.json"
MAX_BYTES = 8192
MAX_AGE_SECONDS = 120
COUNT_KEYS = (
    "spot_open_orders", "spot_open_lists", "futures_positions",
    "futures_open_orders", "futures_algo_orders",
)


def rows(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 10000 or any(not isinstance(x, dict) for x in value):
        raise ValueError("invalid exchange rows")
    return value


def amount(value: object) -> Decimal:
    if not isinstance(value, str) or len(value) > 64:
        raise ValueError("invalid exchange amount")
    number = Decimal(value)
    if not number.is_finite():
        raise ValueError("invalid exchange amount")
    return number


def count_orders(value: object, id_field: str, *, lists: bool = False) -> int:
    result = rows(value)
    for row in result:
        if type(row.get(id_field)) is not int or row[id_field] < 0:
            raise ValueError("invalid order identity")
        if lists:
            children = rows(row.get("orders"))
            if not children or any(not isinstance(child.get("symbol"), str) for child in children):
                raise ValueError("invalid order list")
        elif row.get("symbol") != "BTCUSDT":
            raise ValueError("unexpected order symbol")
    # Spot order lists are account-wide; conservatively count every list.
    return len(result)


def btc_inventory(value: object) -> bool:
    if not isinstance(value, dict):
        raise ValueError("invalid account")
    balances = rows(value.get("balances"))
    btc = [row for row in balances if row.get("asset") == "BTC"]
    if len(btc) != 1:
        raise ValueError("BTC balance missing or ambiguous")
    free, locked = amount(btc[0].get("free")), amount(btc[0].get("locked"))
    if free < 0 or locked < 0:
        raise ValueError("invalid BTC balance")
    return free + locked != 0


def futures_positions(value: object) -> int:
    result = rows(value)
    for row in result:
        if row.get("symbol") != "BTCUSDT" or row.get("positionSide") not in {"BOTH", "LONG", "SHORT"}:
            raise ValueError("invalid position identity")
    identities = [row["positionSide"] for row in result]
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate position identity")
    return sum(amount(row.get("positionAmt")) != 0 for row in result)


def observe(spot: BinanceTestnetBroker | None, futures: BinanceFuturesTestnetBroker | None) -> dict[str, Any]:
    """Fixed GET requests only. Never expose payloads, credentials or error strings."""
    result: dict[str, Any] = dict.fromkeys((*COUNT_KEYS, "spot_btc_inventory"))
    probes: list[tuple[str, Callable[[], Any]]] = []
    if spot is not None:
        probes.extend([
            ("spot_btc_inventory", lambda: btc_inventory(spot._request(
                "GET", "/api/v3/account", signed=True,
            ))),
            ("spot_open_orders", lambda: count_orders(spot._request(
                "GET", "/api/v3/openOrders", params={"symbol": "BTCUSDT"}, signed=True,
            ), "orderId")),
            ("spot_open_lists", lambda: count_orders(spot._request(
                "GET", "/api/v3/openOrderList", signed=True,
            ), "orderListId", lists=True)),
        ])
    if futures is not None:
        probes.extend([
            ("futures_positions", lambda: futures_positions(futures._request(
                "GET", "/fapi/v3/positionRisk", params={"symbol": "BTCUSDT"}, signed=True,
            ))),
            ("futures_open_orders", lambda: count_orders(futures._request(
                "GET", "/fapi/v1/openOrders", params={"symbol": "BTCUSDT"}, signed=True,
            ), "orderId")),
            ("futures_algo_orders", lambda: count_orders(futures._request(
                "GET", "/fapi/v1/openAlgoOrders", params={"symbol": "BTCUSDT"}, signed=True,
            ), "algoId")),
        ])
    for key, probe in probes:
        try:
            result[key] = probe()
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, InvalidOperation, RecursionError):
            pass
    return result


def save_evidence(directory: Path, observation: dict[str, Any], started: datetime) -> None:
    """Only write a private evidence artifact; never initialize or modify the gate."""
    with private_directory(directory) as dir_fd:
        # mkstemp uses the existing trusted gate directory; no new directories.
        fd, name = tempfile.mkstemp(prefix=".readiness-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({
                    "schema_version": 1, "started_at": started.isoformat(),
                    "checked_at": datetime.now(UTC).isoformat(),
                    "exchange": observation, "local": local_state(ROOT / "state"),
                }, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(Path(name).name, EVIDENCE, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            os.fsync(dir_fd)
        finally:
            Path(name).unlink(missing_ok=True)


def configured_brokers() -> tuple[BinanceTestnetBroker | None, BinanceFuturesTestnetBroker | None]:
    spot = futures = None
    try:
        spot = BinanceTestnetBroker(
            os.environ.get("BINANCE_TESTNET_API_KEY", ""),
            os.environ.get("BINANCE_TESTNET_API_SECRET", ""),
        )
    except ValueError:
        pass
    try:
        futures = BinanceFuturesTestnetBroker(
            os.environ.get("BINANCE_FUTURES_TESTNET_API_KEY", ""),
            os.environ.get("BINANCE_FUTURES_TESTNET_API_SECRET", ""),
        )
    except ValueError:
        pass
    return spot, futures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check",))
    parser.parse_args()
    if MaintenanceGate(GATE_DIR).status() not in {"DRAIN", "NORMAL"}:
        print(json.dumps({"result": "GATE_UNAVAILABLE", "restart_authorized": False}))
        return 1
    started = datetime.now(UTC)
    observation = observe(*configured_brokers())
    try:
        save_evidence(GATE_DIR, observation, started)
    except (OSError, ValueError, NotImplementedError, RecursionError):
        print(json.dumps({"result": "EVIDENCE_UNAVAILABLE", "restart_authorized": False}))
        return 1
    print(json.dumps({
        "exchange": observation, "local": local_state(ROOT / "state"),
        "restart_authorized": False,
    }, sort_keys=True))
    return 0 if all(value is not None for value in observation.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
