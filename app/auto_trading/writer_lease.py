"""Cooperative checkout-local trading writer leases.

Locks serialize participating transactions; they cannot fence pre-upgrade
processes or external exchange clients. Never remove lock files while live.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import ParamSpec, TypeVar

from app.auto_trading.maintenance import GATE_DIR, ROOT, SPOT_RECOVERY_PENDING, MaintenanceGate
from app.integrations.hermes3d.runtime_operations import private_directory, private_read
from app.notifications.cutover import bounded_read, process_start

WRITER_DIR = ROOT / "state" / "trading-writers"
NAMES = frozenset({"spot", "futures", "spot-auto", "futures-short", "spot-monitor"})
RUNNERS = frozenset({"spot-auto", "futures-short", "spot-monitor"})
P = ParamSpec("P")
T = TypeVar("T")


class WriterBusy(RuntimeError):
    """No transaction was admitted."""


@contextmanager
def writer_lease(
    name: str, *, directory: Path | None = None, recovery: bool = False,
) -> Iterator[bool]:
    if name not in NAMES or (recovery and name != "spot"):
        raise ValueError("unknown writer scope")
    gate = MaintenanceGate(directory if directory is not None else WRITER_DIR)
    fd = None
    try:
        try:
            gate.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            gate._validate_directory()
            fd = gate._open_private(name + ".lock", os.O_RDWR | os.O_CREAT)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if name in {"spot", "spot-auto", "spot-monitor"} and not recovery:
                pending = gate.directory.parent / "maintenance" / SPOT_RECOVERY_PENDING
                try:
                    pending.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("Spot recovery pending")
        except (OSError, ValueError, NotImplementedError):
            if fd is not None:
                os.close(fd)
                fd = None
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)


def lease_status(name: str, directory: Path) -> str:
    """Read-only observation: absent/unsafe file is not an idle writer."""
    if name not in NAMES:
        return "UNVERIFIED"
    gate = MaintenanceGate(directory)
    try:
        gate._validate_directory()
        fd = gate._open_private(name + ".lock", os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "HELD"
            return "IDLE_OBSERVED"
        finally:
            os.close(fd)
    except (OSError, ValueError, NotImplementedError):
        return "UNVERIFIED"


def tracked_pid_conflict(root: Path, name: str) -> bool:
    """Refuse a second tracked native runner, including one predating leases."""
    try:
        raw = bounded_read(root / "runtime/pids" / (name + ".pid"), 32).strip()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if not raw.isdigit() or not 1 < int(raw) <= 2**31 - 1:
        return True
    pid = int(raw)
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, ValueError, OverflowError):
        return True
    return True


def publish_owner(directory: Path, name: str) -> None:
    """Best-effort PID/start/inode evidence; never substitutes for the held lock."""
    if name not in RUNNERS:
        return
    try:
        start = process_start(bounded_read(Path("/proc/self/stat"), 4096)).decode("ascii")
        with private_directory(directory) as dir_fd:
            with private_read(dir_fd, name + ".lock") as fd:
                info = os.fstat(fd)
            payload = {
                "schema_version": 1, "pid": os.getpid(), "start": start,
                "lock_identity": [info.st_dev, info.st_ino],
            }
            fd, path = tempfile.mkstemp(prefix=".writer-owner-", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(payload, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(Path(path).name, name + "-owner.json", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            finally:
                Path(path).unlink(missing_ok=True)
    except (OSError, ValueError, NotImplementedError, RecursionError):
        return


def owner_observed(directory: Path, name: str, pid: int, start: str) -> bool:
    """Check matching owner evidence and current lock occupancy, not global exclusivity."""
    if name not in RUNNERS or lease_status(name, directory) != "HELD":
        return False
    try:
        with private_directory(directory) as dir_fd:
            with private_read(dir_fd, name + "-owner.json") as fd:
                with os.fdopen(os.dup(fd), "rb") as stream:
                    raw = stream.read(4097)
            with private_read(dir_fd, name + ".lock") as fd:
                info = os.fstat(fd)
        if len(raw) > 4096:
            return False
        data = json.loads(raw)
        return (
            isinstance(data, dict) and type(data.get("schema_version")) is int
            and data["schema_version"] == 1 and type(data.get("pid")) is int
            and data["pid"] == pid and data.get("start") == start
            and data.get("lock_identity") == [info.st_dev, info.st_ino]
            and lease_status(name, directory) == "HELD"
        )
    except (OSError, ValueError, TypeError, NotImplementedError, RecursionError):
        return False


def singleton(name: str) -> Callable[[Callable[P, T]], Callable[P, T]]:
    """Hold a runner lease for its complete process invocation."""
    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
            if tracked_pid_conflict(ROOT, name):
                raise SystemExit("Another tracked writer is running or its identity is unverified")
            with writer_lease(name) as acquired:
                if not acquired:
                    raise SystemExit("Writer singleton busy or unavailable")
                publish_owner(WRITER_DIR, name)
                return function(*args, **kwargs)
        return wrapped
    return decorate


@contextmanager
def required_writer(name: str) -> Iterator[None]:
    with writer_lease(name) as acquired:
        if not acquired:
            raise WriterBusy("Trading writer busy or unavailable")
        yield


@contextmanager
def required_entry(*, gate: MaintenanceGate | None = None) -> Iterator[None]:
    """Keep the existing entry gate held across a manual entry transaction."""
    current = gate if gate is not None else MaintenanceGate(GATE_DIR)
    with current.entry_permission() as mode:
        if mode != "NORMAL":
            raise WriterBusy("Trading entry blocked by maintenance gate")
        yield
