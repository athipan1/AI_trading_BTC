"""Opt-in, trusted host watchdog; start only explicitly requested dead services."""
from __future__ import annotations

import argparse
import json
import logging
import os
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.integrations.hermes_agent import runtime as exporter
from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock
from app.integrations.hermes_agent.secure_policy import clean_environment, private_root
from app.monitoring import runtime_health_service as health
from app.notifications.discord_webhook import TextNotifier
from app.notifications.hermes_discord import ALERT_CHANNEL_ENV, hermes_notifier_from_env

LOGGER = logging.getLogger(__name__)
MODULE = "app.monitoring.runtime_recovery"
TARGETS = ("trusted-exporter", "health-monitor")
LEASE = "watchdog.lock"
CONTROL = "control.lock"
LOG = "watchdog.log"
INTERVAL = 30
COOLDOWN_SECONDS = 300
WINDOW_SECONDS = 3600
MAX_ATTEMPTS = 3
HISTORY_LIMIT = 200
TERMUX_PREFIX = "/data/data/com.termux/files/usr"


def recovery_root() -> Path:
    root = private_root() / "runtime-recovery"
    root.mkdir(mode=0o700, exist_ok=True)
    meta = root.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise PermissionError("private watchdog directory required")
    return root


def target(name: str, hermes_root: Path) -> tuple[Path, str, str]:
    if name == "trusted-exporter":
        return hermes_root, exporter.LEASE, exporter.CONTROL
    if name == "health-monitor":
        # Reuse the existing validated private health root.
        root = health.monitor_root()
        if root.parent != hermes_root:
            raise PermissionError("unexpected health root")
        return root, health.LEASE, health.CONTROL
    raise ValueError("target not allowlisted")


def observe(root: Path, lease: str) -> str:
    if not health.marker(root, "enabled") or not health.marker(root, "run"):
        return "NOT_REQUESTED"
    return "LEASE_ACTIVE" if lock_busy(root / lease) else "REQUESTED_DEAD"


def _start_target(name: str, root: Path) -> bool:
    if name == "trusted-exporter":
        return exporter.start(root)
    if name == "health-monitor":
        return health.start(root)
    raise ValueError("target not allowlisted")


def _record(
    root: Path, state: dict[str, Any], name: str, kind: str, now: datetime,
    *, result: str,
) -> dict[str, Any]:
    history = state.setdefault("history", [])
    event = {
        "service": name, "kind": kind, "at": now.isoformat(), "result": result,
    }
    history.append(event)
    state["history"] = history[-HISTORY_LIMIT:]
    health.save_state(root, state)
    return event


def _escalate(
    root: Path, state: dict[str, Any], name: str, now: datetime, notifier: TextNotifier | None,
) -> None:
    row = state["targets"][name]
    row["latched"] = True
    event = _record(root, state, name, "ESCALATION", now, result="ATTEMPTING")
    # Persist the latch before delivery: an interrupted POST is not replayed.
    if notifier is None:
        event["result"] = "NOT_CONFIGURED"
    else:
        try:
            ack = notifier.send_text(
                "AI Trading BTC | Safe Recovery | OPERATOR REQUIRED\n"
                f"Service: {name}\nAutomatic start limit reached.\n"
                "No trading execution or promotion authority."
            )
            event["result"] = "CONFIRMED" if ack.get("sent") is True else "UNCONFIRMED"
        except Exception as exc:
            event["result"] = "UNCONFIRMED"
            LOGGER.warning("Recovery escalation unconfirmed (%s)", type(exc).__name__)
    health.save_state(root, state)


def tick(root: Path, notifier: TextNotifier | None, *, now: datetime) -> dict[str, Any]:
    state = health.read_state(root)
    for event in state.get("history", []):
        if event.get("result") == "ATTEMPTING":
            event["result"] = "UNCONFIRMED"
    targets = state.setdefault("targets", {})
    for name in TARGETS:
        row = targets.setdefault(name, {"bad": 0, "attempts": [], "latched": False})
        try:
            service_root, lease, control = target(name, root.parent)
            observed = observe(service_root, lease)
        except (OSError, ValueError):
            row["observed"] = "UNKNOWN"
            row["bad"] = 0
            continue
        row["observed"] = observed
        row["bad"] = min(2, row["bad"] + 1) if observed == "REQUESTED_DEAD" else 0
        if row["bad"] < 2 or row["latched"]:
            continue
        # A backwards wall clock must not erase the budget or permit a retry.
        attempts = [datetime.fromisoformat(value) for value in row["attempts"]]
        if any(value > now for value in attempts):
            row["observed"] = "CLOCK_UNCERTAIN"
            continue
        attempts = [value for value in attempts if (now - value).total_seconds() < WINDOW_SECONDS]
        row["attempts"] = [value.isoformat() for value in attempts]
        if attempts and (now - attempts[-1]).total_seconds() < COOLDOWN_SECONDS:
            continue
        # Serialize with operator start/stop. Never remove a run marker, kill a
        # live process, adopt an unmanaged worker or automatically enable one.
        try:
            fd = private_fd(service_root / control)
            try:
                if not try_lock(fd):
                    continue
                if not health.marker(root, "enabled") or not health.marker(root, "run"):
                    break
                if observe(service_root, lease) != "REQUESTED_DEAD":
                    row["bad"] = 0
                    continue
                if len(attempts) >= MAX_ATTEMPTS:
                    _escalate(root, state, name, now, notifier)
                    continue
                row["attempts"].append(now.isoformat())
                row["bad"] = 0
                event = _record(root, state, name, "START_ATTEMPT", now, result="ATTEMPTING")
                try:
                    accepted = _start_target(name, service_root)
                    event["result"] = "START_ACCEPTED" if accepted else "START_REFUSED"
                except Exception as exc:
                    event["result"] = "START_FAILED"
                    LOGGER.warning("Safe start failed (%s)", type(exc).__name__)
                health.save_state(root, state)
            finally:
                os.close(fd)
        except (OSError, ValueError):
            row["observed"] = "CONTROL_UNAVAILABLE"
    state["checked_at"] = now.isoformat()
    health.save_state(root, state)
    return state


def status(root: Path) -> dict[str, Any]:
    state = health.read_state(root)
    requested = health.marker(root, "run")
    active = lock_busy(root / LEASE)
    checked = state.get("checked_at")
    age = None if checked is None else int(
        (datetime.now(UTC) - datetime.fromisoformat(checked)).total_seconds()
    )
    if not requested:
        lifecycle = "STOPPING" if active else "STOPPED"
    elif not active:
        lifecycle = "FAILED"
    elif age is None:
        lifecycle = "STARTING"
    else:
        lifecycle = "RUNNING" if 0 <= age <= 180 else "STALE"
    return {
        "watchdog": lifecycle, "enabled": health.marker(root, "enabled"),
        "run_requested": requested, "checked_at": checked, "check_age_seconds": age,
        "allowlist": TARGETS, "targets": state.get("targets", {}),
        "history": state.get("history", [])[-10:],
        "trade_execution": False, "promotion_allowed": False,
    }


def worker_environment() -> dict[str, str]:
    env = clean_environment(dict(os.environ))
    for name in ("BTC_NOTIFICATION_CHANNEL", ALERT_CHANNEL_ENV):
        if name in os.environ:
            env[name] = os.environ[name]
    # This watchdog is a trusted host launcher, not an AI or exporter worker.
    # Only its own process needs the exact native exec shim to spawn children.
    preload = os.environ.get("LD_PRELOAD", "")
    if env.get("PREFIX") == TERMUX_PREFIX and preload in {
        f"{TERMUX_PREFIX}/lib/libtermux-exec.so",
        f"{TERMUX_PREFIX}/lib/libtermux-exec-ld-preload.so",
    } and Path(preload).is_file():
        env["LD_PRELOAD"] = preload
    return env


def start(root: Path) -> bool:
    if not health.marker(root, "enabled"):
        return True
    fd = private_fd(root / LEASE)
    try:
        if not try_lock(fd):
            return health.marker(root, "run")
        health.read_state(root)
        hermes_notifier_from_env()
        health.mark(root, "run")
        with os.fdopen(private_fd(root / LOG, append=True), "ab") as log:
            subprocess.Popen(
                [sys.executable, "-m", MODULE, "watch", "--lease-fd", str(fd)],
                cwd=health.REPO, env=worker_environment(), stdin=subprocess.DEVNULL,
                stdout=log, stderr=log, start_new_session=True, pass_fds=(fd,),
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


def watch(root: Path, lease_fd: int) -> None:
    actual = os.fstat(lease_fd)
    expected = (root / LEASE).lstat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino) or not try_lock(lease_fd):
        raise PermissionError("invalid watchdog lease")
    os.set_inheritable(lease_fd, False)
    notifier = hermes_notifier_from_env()
    while health.marker(root, "enabled") and health.marker(root, "run"):
        tick(root, notifier, now=datetime.now(UTC))
        deadline = time.monotonic() + INTERVAL
        while health.marker(root, "run") and time.monotonic() < deadline:
            time.sleep(0.25)


def reset(root: Path) -> None:
    if health.marker(root, "run") or lock_busy(root / LEASE):
        raise RuntimeError("stop watchdog before resetting budget")
    state = health.read_state(root)
    for name in TARGETS:
        row = state.setdefault("targets", {}).setdefault(name, {})
        row.update(bad=0, attempts=[], latched=False)
        _record(root, state, name, "OPERATOR_RESET", datetime.now(UTC), result="RESET")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("start", "resume", "stop", "disable", "status", "reset", "watch"),
    )
    parser.add_argument("--lease-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        root = recovery_root()
        if args.command == "watch":
            if args.lease_fd is None:
                raise PermissionError("managed lease required")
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
                    raise BlockingIOError("watchdog lifecycle busy")
                if args.command == "start":
                    health.mark(root, "enabled")
                    ok = start(root)
                elif args.command == "resume":
                    ok = start(root)
                elif args.command == "reset":
                    if (
                        not sys.stdin.isatty()
                        or input("Type RESET RECOVERY BUDGET: ") != "RESET RECOVERY BUDGET"
                    ):
                        raise PermissionError("operator confirmation required")
                    reset(root)
                else:
                    if args.command == "disable":
                        (root / "enabled").unlink(missing_ok=True)
                    ok = stop(root)
            finally:
                os.close(fd)
        print(json.dumps(status(root), sort_keys=True))
        return 0 if ok else 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, NotImplementedError) as exc:
        LOGGER.error("Safe recovery unavailable (%s)", type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
