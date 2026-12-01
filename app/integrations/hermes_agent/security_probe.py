"""Preflight from the separate Agent UID; a probe is not a substitute for OS isolation."""
from __future__ import annotations

import argparse
import ipaddress
import os
import socket
from pathlib import Path


def check_uid_and_canary(trading_uid: int, canary: Path) -> None:
    if trading_uid <= 0 or os.getuid() in (0, trading_uid):
        raise PermissionError("Agent must use a distinct unprivileged OS UID")
    try:
        with canary.open("rb"):
            pass
    except (PermissionError, FileNotFoundError):
        # Operator must independently confirm the actual canary exists on the trading side.
        return
    raise PermissionError("Trading private canary is accessible")


def check_network(hosts: list[str]) -> None:
    for host in {"127.0.0.1", "::1", *hosts}:
        ipaddress.ip_address(host)
        for port in (8000, 3000):
            try:
                with socket.create_connection((host, port), timeout=1):
                    raise RuntimeError("Trading or Office endpoint reachable from Agent")
            except OSError:
                continue


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trading-uid", type=int, required=True)
    parser.add_argument("--canary", type=Path, required=True)
    parser.add_argument("--trading-ip", action="append", required=True)
    args = parser.parse_args()
    try:
        check_uid_and_canary(args.trading_uid, args.canary)
        check_network(args.trading_ip)
        if any(name.startswith(("BINANCE_", "CCXT_")) for name in os.environ):
            raise PermissionError("Trading credentials may be inherited")
    except (OSError, ValueError, RuntimeError):
        print("BLOCKED: isolation probe failed; do not start Hermes")
        return 1
    print("PROBE PASS: verify firewall, actual canary and Hermes tool inventory before enabling")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
