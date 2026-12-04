"""Trusted Termux-side exporter lifecycle. Never launches the general-purpose Agent."""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.integrations.hermes_agent.exporter import export_snapshot
from app.integrations.hermes_agent.restricted_gateway import FULL_AGENT_STATUS, MODE
from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock
from app.integrations.hermes_agent.secure_policy import clean_environment, private_root
from app.integrations.hermes_agent.snapshot import read_snapshot

LOGGER = logging.getLogger(__name__)
MODULE = "app.integrations.hermes_agent.runtime"
LEASE = "exporter.lock"
CONTROL = "exporter-control.lock"
LOG = "exporter.log"
STATE = "exporter.state"
STATES = frozenset({"STARTING", "HEALTHY", "DEGRADED", "FAILED", "STOPPED"})
REFRESH_SECONDS = 300.0
MIN_RETRY_SECONDS = 5.0
MAX_RETRY_SECONDS = 60.0
STOP_TIMEOUT = 20.0


def marker(root: Path, name: str) -> bool:
    try:
        fd = private_fd(root / name, create=False)
    except FileNotFoundError:
        return False
    os.close(fd)
    return True


def mark(root: Path, name: str) -> None:
    os.close(private_fd(root / name))


@contextmanager
def service_lock(root: Path) -> Iterator[int | None]:
    fd = private_fd(root / LEASE)
    try:
        yield fd if try_lock(fd) else None
    finally:
        os.close(fd)


@contextmanager
def control(root: Path) -> Iterator[None]:
    fd = private_fd(root / CONTROL)
    try:
        if not try_lock(fd):
            raise BlockingIOError("another exporter lifecycle operation is active")
        yield
    finally:
        os.close(fd)


def report(root: Path, value: str) -> None:
    if value not in STATES:
        raise ValueError("invalid exporter state")
    temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(value.encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, root / STATE)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def last_state(root: Path) -> str:
    try:
        fd = private_fd(root / STATE, create=False)
    except FileNotFoundError:
        return "STOPPED"
    with os.fdopen(fd, "rb") as stream:
        value = stream.read(32).decode("ascii", errors="replace")
    return value if value in STATES else "FAILED"


def status(root: Path) -> dict[str, object]:
    enabled = marker(root, "enabled")
    requested = marker(root, "run")
    running = lock_busy(root / LEASE)
    snapshot = read_snapshot(root / "research.json")
    previous = last_state(root)
    if running:
        if not enabled or not requested:
            health = "STOPPING"
        elif previous in {"STARTING", "DEGRADED", "FAILED"}:
            health = previous
        elif previous == "HEALTHY" and snapshot["status"] == "AVAILABLE":
            health = "HEALTHY"
        else:
            health = "DEGRADED"
    elif enabled and requested:
        health = "FAILED"
    else:
        health = "STOPPED" if enabled else "DISABLED"
    return {
        "enabled": enabled,
        "exporter": "RUNNING" if running else "STOPPED",
        "exporter_health": health,
        "run_requested": requested,
        "last_refresh_state": previous,
        "snapshot": snapshot["status"],
        "snapshot_age_seconds": snapshot.get("snapshot_age_seconds"),
        "snapshot_captured_at": snapshot.get("captured_at"),
        "hermes_agent": "EXTERNAL_ISOLATED_PROFILE_NOT_MANAGED",
        "same_uid_full_agent": FULL_AGENT_STATUS,
        "restricted_gateway": MODE,
        "restricted_gateway_network_service": False,
    }


def _requested(root: Path) -> bool:
    return marker(root, "enabled") and marker(root, "run")


def _wait(root: Path, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while _requested(root):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.25, remaining))


def _watch_loop(root: Path) -> None:
    retry = MIN_RETRY_SECONDS
    while _requested(root):
        try:
            export_snapshot(root / "research.json")
        except (OSError, ValueError, http.client.HTTPException, RecursionError) as exc:
            report(root, "DEGRADED")
            LOGGER.warning("Snapshot refresh failed (%s); retry in %.0fs", type(exc).__name__, retry)
            _wait(root, retry)
            retry = min(retry * 2, MAX_RETRY_SECONDS)
        else:
            report(root, "HEALTHY")
            LOGGER.info("Research snapshot refreshed")
            retry = MIN_RETRY_SECONDS
            _wait(root, REFRESH_SECONDS)
    report(root, "STOPPED")


def watch(root: Path, lease_fd: int | None = None) -> None:
    if lease_fd is None:
        # Retain the legacy operator-only foreground command.
        with service_lock(root) as lock:
            if lock is not None:
                _watch_loop(root)
        return
    actual = os.fstat(lease_fd)
    expected = (root / LEASE).lstat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino) or not try_lock(lease_fd):
        raise PermissionError("invalid exporter lease")
    os.set_inheritable(lease_fd, False)
    _watch_loop(root)


def start(root: Path) -> bool:
    """Caller holds control lock. Transfer the lifetime lease to exactly one child."""
    if not marker(root, "enabled"):
        return True
    fd = private_fd(root / LEASE)
    try:
        if not try_lock(fd):
            return marker(root, "run")
        mark(root, "run")
        report(root, "STARTING")
        repo = Path(__file__).resolve().parents[3]
        try:
            with os.fdopen(private_fd(root / LOG, append=True), "ab") as log:
                subprocess.Popen(
                    [sys.executable, "-m", MODULE, "watch", "--lease-fd", str(fd)],
                    cwd=repo, env=clean_environment(dict(os.environ)), stdin=subprocess.DEVNULL,
                    stdout=log, stderr=log, start_new_session=True, pass_fds=(fd,),
                )
        except (OSError, ValueError, NotImplementedError) as exc:
            report(root, "FAILED")
            LOGGER.error("Exporter startup failed: %s (errno=%s)", type(exc).__name__,
                         exc.errno if isinstance(exc, OSError) else None)
            raise
        return True
    finally:
        # Do not unlock: the inherited open file description owns the lease.
        os.close(fd)


def stop(root: Path, *, timeout: float = STOP_TIMEOUT) -> bool:
    (root / "run").unlink(missing_ok=True)
    deadline = time.monotonic() + timeout
    while lock_busy(root / LEASE):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    report(root, "STOPPED")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("enable", "disable", "start", "stop", "restart", "status", "watch"),
    )
    parser.add_argument("--lease-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO)
    try:
        root = private_root()
        if args.command == "watch":
            try:
                watch(root, args.lease_fd)
            finally:
                if args.lease_fd is not None:
                    os.close(args.lease_fd)
            return 0
        if args.lease_fd is not None:
            raise ValueError("unexpected lease")
        ok = True
        if args.command != "status":
            with control(root):
                if args.command in ("enable", "disable") and not sys.stdin.isatty():
                    raise PermissionError("interactive operator required")
                if args.command == "enable":
                    mark(root, "enabled")
                    ok = start(root)
                elif args.command == "disable":
                    (root / "enabled").unlink(missing_ok=True)
                    ok = stop(root)
                elif args.command == "start":
                    ok = start(root)
                elif args.command == "stop":
                    ok = stop(root)
                elif args.command == "restart":
                    ok = stop(root) and start(root)
        print(json.dumps(status(root)))
        return 0 if ok else 1
    except (OSError, ValueError, NotImplementedError) as exc:
        LOGGER.error("Hermes trusted exporter lifecycle failed: %s (errno=%s)",
                     type(exc).__name__, exc.errno if isinstance(exc, OSError) else None)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
