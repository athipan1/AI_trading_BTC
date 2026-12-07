"""Cooperative checkout-local trading writer leases.

Locks serialize participating transactions; they cannot fence pre-upgrade
processes or external exchange clients. Never remove lock files while live.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import ParamSpec, TypeVar

from app.auto_trading.maintenance import GATE_DIR, ROOT, MaintenanceGate

WRITER_DIR = ROOT / "state" / "trading-writers"
NAMES = frozenset({"spot", "futures", "spot-auto", "futures-short", "spot-monitor"})
P = ParamSpec("P")
T = TypeVar("T")


class WriterBusy(RuntimeError):
    """No transaction was admitted."""


@contextmanager
def writer_lease(name: str, *, directory: Path | None = None) -> Iterator[bool]:
    if name not in NAMES:
        raise ValueError("unknown writer scope")
    gate = MaintenanceGate(directory if directory is not None else WRITER_DIR)
    fd = None
    try:
        try:
            gate.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            gate._validate_directory()
            fd = gate._open_private(name + ".lock", os.O_RDWR | os.O_CREAT)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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


def singleton(name: str) -> Callable[[Callable[P, T]], Callable[P, T]]:
    """Hold a runner lease for its complete process invocation."""
    def decorate(function: Callable[P, T]) -> Callable[P, T]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
            with writer_lease(name) as acquired:
                if not acquired:
                    raise SystemExit("Writer singleton busy or unavailable")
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
