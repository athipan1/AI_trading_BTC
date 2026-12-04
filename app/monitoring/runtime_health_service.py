"""Independent trusted host monitor. No trading credentials or trading authority."""
from __future__ import annotations

import argparse
import json
import logging
import os
import stat
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock
from app.integrations.hermes_agent.secure_policy import clean_environment, private_root
from app.monitoring.runtime_health import advance, collect, message
from app.notifications.discord_webhook import TextNotifier
from app.notifications.hermes_discord import ALERT_CHANNEL_ENV, hermes_notifier_from_env

LOGGER = logging.getLogger(__name__)
MODULE = "app.monitoring.runtime_health_service"
REPO = Path(__file__).resolve().parents[2]
LEASE = "monitor.lock"
CONTROL = "control.lock"
STATE = "incidents.json"
LOG = "monitor.log"
INTERVAL = 30
MAX_STATE_BYTES = 262144


def monitor_root() -> Path:
    root = private_root() / "runtime-health"
    root.mkdir(mode=0o700, exist_ok=True)
    meta = root.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise PermissionError("private health monitor directory required")
    return root


def marker(root: Path, name: str) -> bool:
    try:
        fd = private_fd(root / name, create=False)
    except FileNotFoundError:
        return False
    os.close(fd)
    return True


def mark(root: Path, name: str) -> None:
    os.close(private_fd(root / name))


def read_state(root: Path) -> dict[str, Any]:
    try:
        fd = private_fd(root / STATE, create=False)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(MAX_STATE_BYTES + 1)
    if len(raw) > MAX_STATE_BYTES:
        raise ValueError("health state oversized")
    state = json.loads(raw)
    if not isinstance(state, dict):
        raise ValueError("invalid health state")
    return state


def save_state(root: Path, state: dict[str, Any]) -> None:
    temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            temp = Path(stream.name)
            data = json.dumps(state, allow_nan=False, sort_keys=True).encode()
            if len(data) > MAX_STATE_BYTES:
                raise ValueError("health state oversized")
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, root / STATE)
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def tick(
    root: Path, observations: dict[str, str], notifier: TextNotifier | None, *, now: datetime,
) -> dict[str, Any]:
    state = read_state(root)
    # An interrupted delivery may already have reached Discord. Never replay it.
    for event in state.get("history", []):
        if event.get("delivery") in {"PENDING", "ATTEMPTING"}:
            event["delivery"] = "UNCONFIRMED"
    events = advance(state, observations, now=now)
    save_state(root, state)
    for event in events:
        if notifier is None:
            event["delivery"] = "NOT_CONFIGURED"
            save_state(root, state)
            continue
        event["delivery"] = "ATTEMPTING"
        save_state(root, state)
        try:
            ack = notifier.send_text(message(event))
            event["delivery"] = "CONFIRMED" if ack.get("sent") is True else "UNCONFIRMED"
        except Exception as exc:
            # Do not leak transport details, raw API errors or credentials.
            event["delivery"] = "UNCONFIRMED"
            LOGGER.warning("Health notification unconfirmed (%s)", type(exc).__name__)
        save_state(root, state)
    return state


def status(root: Path) -> dict[str, Any]:
    state = read_state(root)
    running = lock_busy(root / LEASE)
    requested = marker(root, "run")
    checked = state.get("checked_at")
    age = None
    if checked:
        age = int((datetime.now(UTC) - datetime.fromisoformat(checked)).total_seconds())
    health = "STOPPED"
    if requested:
        health = "FAILED" if not running else "STARTING" if age is None else (
            "RUNNING" if 0 <= age <= 180 else "STALE"
        )
    elif running:
        health = "STOPPING"
    return {
        "monitor": health, "enabled": marker(root, "enabled"),
        "run_requested": requested, "checked_at": checked, "check_age_seconds": age,
        "services": state.get("services", {}),
        "history": state.get("history", [])[-10:],
        "trade_execution": False, "promotion_allowed": False,
    }


def watch(root: Path, lease_fd: int) -> None:
    actual = os.fstat(lease_fd)
    expected = (root / LEASE).lstat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino) or not try_lock(lease_fd):
        raise PermissionError("invalid health monitor lease")
    os.set_inheritable(lease_fd, False)
    notifier = hermes_notifier_from_env()
    while marker(root, "enabled") and marker(root, "run"):
        tick(root, collect(REPO, root.parent), notifier, now=datetime.now(UTC))
        deadline = time.monotonic() + INTERVAL
        while marker(root, "run") and time.monotonic() < deadline:
            time.sleep(0.25)


def start(root: Path) -> bool:
    if not marker(root, "enabled"):
        return True
    fd = private_fd(root / LEASE)
    try:
        if not try_lock(fd):
            return marker(root, "run")
        # Validate state and notification config before launching.
        read_state(root)
        hermes_notifier_from_env()
        mark(root, "run")
        env = clean_environment(dict(os.environ))
        for name in ("BTC_NOTIFICATION_CHANNEL", ALERT_CHANNEL_ENV):
            if name in os.environ:
                env[name] = os.environ[name]
        with os.fdopen(private_fd(root / LOG, append=True), "ab") as log:
            subprocess.Popen(
                [sys.executable, "-m", MODULE, "watch", "--lease-fd", str(fd)],
                cwd=REPO, env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=log, start_new_session=True, pass_fds=(fd,),
            )
        return True
    finally:
        os.close(fd)


def stop(root: Path, *, timeout: float = 30) -> bool:
    (root / "run").unlink(missing_ok=True)
    deadline = time.monotonic() + timeout
    while lock_busy(root / LEASE):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("start", "resume", "stop", "disable", "restart", "status", "watch"),
    )
    parser.add_argument("--lease-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        root = monitor_root()
        if args.command == "watch":
            if args.lease_fd is None:
                raise ValueError("managed lease required")
            try:
                watch(root, args.lease_fd)
            finally:
                os.close(args.lease_fd)
            return 0
        if args.lease_fd is not None:
            raise ValueError("unexpected lease")
        ok = True
        if args.command != "status":
            fd = private_fd(root / CONTROL)
            try:
                if not try_lock(fd):
                    raise BlockingIOError("health lifecycle busy")
                if args.command == "start":
                    mark(root, "enabled")
                    ok = start(root)
                elif args.command == "resume":
                    ok = start(root)
                elif args.command == "restart":
                    ok = stop(root) and start(root)
                elif args.command == "disable":
                    (root / "enabled").unlink(missing_ok=True)
                    ok = stop(root)
                else:
                    ok = stop(root)
            finally:
                os.close(fd)
        print(json.dumps(status(root), sort_keys=True))
        return 0 if ok else 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, NotImplementedError) as exc:
        LOGGER.error("Runtime health monitor unavailable (%s)", type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
