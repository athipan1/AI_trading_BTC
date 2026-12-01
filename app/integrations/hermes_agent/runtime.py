"""Trusted Termux-side exporter lifecycle. Never launches the general-purpose Agent."""
from __future__ import annotations

import argparse
import fcntl
import http.client
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from app.integrations.hermes_agent.exporter import export_snapshot
from app.integrations.hermes_agent.restricted_gateway import FULL_AGENT_STATUS, MODE
from app.integrations.hermes_agent.secure_policy import clean_environment, private_root
from app.integrations.hermes_agent.snapshot import read_snapshot

LOGGER = logging.getLogger(__name__)


@contextmanager
def service_lock(root: Path) -> Iterator[BinaryIO | None]:
    with (root / "exporter.lock").open("a+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield None
            return
        try:
            yield stream
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def status(root: Path) -> dict[str, object]:
    with service_lock(root) as lock:
        running = lock is None
    return {
        "enabled": (root / "enabled").exists(),
        "exporter": "RUNNING" if running else "STOPPED",
        "snapshot": read_snapshot(root / "research.json")["status"],
        "hermes_agent": "EXTERNAL_ISOLATED_PROFILE_NOT_MANAGED",
        "same_uid_full_agent": FULL_AGENT_STATUS,
        "restricted_gateway": MODE,
        "restricted_gateway_network_service": False,
    }


def watch(root: Path) -> None:
    with service_lock(root) as lock:
        if lock is None:
            return
        next_run = 0.0
        while (root / "enabled").exists() and (root / "run").exists():
            if time.monotonic() >= next_run:
                try:
                    export_snapshot(root / "research.json")
                    LOGGER.info("Research snapshot refreshed")
                except (OSError, ValueError, http.client.HTTPException, RecursionError) as exc:
                    LOGGER.warning("Snapshot refresh failed (%s); previous data expires", type(exc).__name__)
                next_run = time.monotonic() + 300
            time.sleep(2)


def start(root: Path) -> None:
    if not (root / "enabled").exists():
        return
    (root / "run").touch()
    if status(root)["exporter"] == "RUNNING":
        return
    repo = Path(__file__).resolve().parents[3]
    with (root / "exporter.log").open("ab") as log:
        subprocess.Popen(
            [sys.executable, "-m", "app.integrations.hermes_agent.runtime", "watch"],
            cwd=repo, env=clean_environment(dict(os.environ)), stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, start_new_session=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("enable", "disable", "start", "stop", "status", "watch"))
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    try:
        root = private_root()
        if args.command in ("enable", "disable") and not sys.stdin.isatty():
            raise PermissionError("interactive operator required")
        if args.command == "enable":
            (root / "enabled").touch()
            start(root)
        elif args.command == "disable":
            (root / "enabled").unlink(missing_ok=True)
            (root / "run").unlink(missing_ok=True)
        elif args.command == "start":
            start(root)
        elif args.command == "stop":
            (root / "run").unlink(missing_ok=True)
        elif args.command == "watch":
            watch(root)
            return 0
        print(json.dumps(status(root)))
        return 0
    except (OSError, ValueError):
        LOGGER.error("Hermes trusted exporter lifecycle failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
