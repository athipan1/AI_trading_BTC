"""Opt-in, local lifecycle for the trusted FREE_ONLY restricted Discord client."""
from __future__ import annotations

import argparse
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

from app.integrations.hermes_agent.restricted_client import poll
from app.integrations.hermes_agent.restricted_config import load_config
from app.integrations.hermes_agent.restricted_transport import RemoteError
from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock
from app.integrations.hermes_agent.secure_policy import clean_environment, private_root

LOGGER = logging.getLogger(__name__)
ENABLED = "restricted-managed.enabled"
RUN = "restricted-managed.run"
LEASE = "restricted-managed.lock"
CONTROL = "restricted-control.lock"
CLIENT_LOCK = "restricted-client.lock"
STATE = "restricted-managed.state"
LOG = "restricted-managed.log"
STATES = frozenset({"STARTING", "RUNNING", "DEGRADED", "BACKOFF", "FAILED", "STOPPED"})
STOP_TIMEOUT = 30.0
STARTUP_ATTEMPTS = 3
STARTUP_BACKOFF = 60.0
MODULE = "app.integrations.hermes_agent.client_runtime"


def marker(root: Path, name: str) -> bool:
    try:
        fd = private_fd(root / name, create=False)
    except FileNotFoundError:
        return False
    os.close(fd)
    return True


def mark(root: Path, name: str) -> None:
    os.close(private_fd(root / name))


def state(root: Path, value: str) -> None:
    if value not in STATES:
        raise ValueError("invalid runtime state")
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


@contextmanager
def control(root: Path) -> Iterator[None]:
    fd = private_fd(root / CONTROL)
    try:
        if not try_lock(fd):
            raise BlockingIOError("another lifecycle operation is active")
        yield
    finally:
        os.close(fd)


def status(root: Path) -> dict[str, object]:
    enabled = marker(root, ENABLED)
    requested = marker(root, RUN)
    managed = lock_busy(root / LEASE)
    client = lock_busy(root / CLIENT_LOCK)
    last = last_state(root)
    if managed:
        if not requested or not enabled:
            service = "STOPPING"
        elif last in ("STARTING", "BACKOFF", "FAILED"):
            service = last
        elif client:
            service = last if last in ("RUNNING", "DEGRADED") else "STARTING"
        else:
            service = "STARTING"
    elif client:
        service = "MANUAL_RUNNING"
    elif enabled and requested:
        service = "FAILED"  # includes unexpected supervisor termination
    else:
        service = "STOPPED" if enabled else "DISABLED"
    return {
        "restricted_client": service,
        "managed_enabled": enabled,
        "run_requested": requested,
        "supervisor_active": managed,
        "client_lock_active": client,
        "last_state": last,
        "managed_model_policy": "FREE_ONLY",
        "managed_zdr_required": True,
        "full_hermes": "BLOCKED_REQUIRES_ISOLATION",
        "trade_execution": False,
        "promotion_allowed": False,
    }


def start(root: Path) -> bool:
    """Caller holds control lock. Transfer the lifetime lease to one child."""
    if not marker(root, ENABLED):
        return True
    fd = private_fd(root / LEASE)
    try:
        if not try_lock(fd):
            return marker(root, RUN)
        if lock_busy(root / CLIENT_LOCK):
            return False  # never adopt/kill an unmanaged (possibly paid) client
        state(root, "STARTING")
        mark(root, RUN)
        repo = Path(__file__).resolve().parents[3]
        try:
            load_config(root)
            with os.fdopen(private_fd(root / LOG, append=True), "ab") as log:
                subprocess.Popen(
                    [sys.executable, "-m", MODULE, "watch", "--lease-fd", str(fd)],
                    cwd=repo, env=clean_environment(dict(os.environ)), stdin=subprocess.DEVNULL,
                    stdout=log, stderr=log, start_new_session=True, pass_fds=(fd,),
                )
        except (OSError, ValueError) as exc:
            state(root, "FAILED")
            # Safe diagnostics: never print the exception message, argv or environment.
            LOGGER.error("Managed startup failed: %s (errno=%s)", type(exc).__name__,
                         exc.errno if isinstance(exc, OSError) else None)
            raise
        return True
    finally:
        # Do not LOCK_UN: the child's inherited open file description holds the lease.
        os.close(fd)


def stop(root: Path, *, timeout: float = STOP_TIMEOUT) -> bool:
    """Cooperative shutdown, no signal sent to a possibly recycled PID."""
    (root / RUN).unlink(missing_ok=True)
    deadline = time.monotonic() + timeout
    while lock_busy(root / LEASE):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    if lock_busy(root / CLIENT_LOCK):
        return False  # manual process is the operator's responsibility
    state(root, "STOPPED")
    return True


def watch(root: Path, lease_fd: int) -> int:
    """Run the existing client in this detached process; retry transient startup only."""
    actual = os.fstat(lease_fd)
    expected = (root / LEASE).lstat()
    if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino) or not try_lock(lease_fd):
        raise PermissionError("invalid supervisor lease")
    os.set_inheritable(lease_fd, False)

    def stopping() -> bool:
        return not (marker(root, ENABLED) and marker(root, RUN))

    ready = False
    previous = ""

    def report(value: str) -> None:
        nonlocal ready, previous
        if value == "RUNNING":
            ready = True
        if value != previous:
            state(root, value)
            previous = value

    for attempt in range(STARTUP_ATTEMPTS):
        if stopping():
            break
        try:
            report("STARTING")
            cfg = load_config(root)
            poll(root, cfg, allow_paid=False, should_stop=stopping, on_health=report)
            if stopping():
                break
            report("FAILED")
            return 1
        except RemoteError as exc:
            transient = exc.code in (0, 429) or 500 <= exc.code <= 599
            # A ready client already handles transient polling failures. Never replay
            # commands or reset its analysis budget by restarting after fatal failure.
            if ready or not transient or attempt + 1 == STARTUP_ATTEMPTS:
                report("FAILED")
                LOGGER.warning("Managed client stopped (remote failure %d)", exc.code)
                return 1
            report("BACKOFF")
            LOGGER.warning("Managed client startup backoff")
            deadline = time.monotonic() + STARTUP_BACKOFF
            while not stopping() and time.monotonic() < deadline:
                time.sleep(0.25)
        except (OSError, ValueError, NotImplementedError):
            report("FAILED")
            LOGGER.error("Managed client blocked; no trading authority granted")
            return 1
    report("STOPPED")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command", choices=("enable", "disable", "start", "stop", "restart", "status", "watch"),
    )
    parser.add_argument("--lease-fd", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger("app.integrations.hermes_agent.restricted_client").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        root = private_root()
        if args.command == "watch":
            if args.lease_fd is None:
                raise PermissionError("managed lease required")
            try:
                return watch(root, args.lease_fd)
            finally:
                os.close(args.lease_fd)
        if args.lease_fd is not None:
            raise ValueError("unexpected lease")
        ok = True
        if args.command != "status":
            with control(root):
                if args.command in ("enable", "disable"):
                    if not sys.stdin.isatty() or not sys.stdout.isatty():
                        raise PermissionError("interactive operator required")
                if args.command == "enable":
                    if input("Type ENABLE MANAGED AI to confirm: ") != "ENABLE MANAGED AI":
                        raise PermissionError("operator did not confirm")
                    load_config(root)
                    mark(root, ENABLED)
                    ok = start(root)
                elif args.command == "disable":
                    (root / ENABLED).unlink(missing_ok=True)
                    ok = stop(root)
                elif args.command == "start":
                    ok = start(root)
                elif args.command == "stop":
                    ok = stop(root)
                elif args.command == "restart":
                    ok = stop(root) and start(root)
        print(json.dumps(status(root)))
        return 0 if ok else 1
    except (OSError, ValueError, EOFError, NotImplementedError):
        LOGGER.error("Managed restricted lifecycle unavailable; trading unaffected")
        return 1
    except KeyboardInterrupt:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
