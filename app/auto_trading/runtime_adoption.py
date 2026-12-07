"""Best-effort PID-bound evidence of the gate used by live automatic engines."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import MaintenanceGate
from app.integrations.hermes3d.runtime_operations import private_directory, private_read, timestamp
from app.notifications.cutover import bounded_read, matches_process, process_start

ENGINES = {
    "spot-auto": "scripts/run_binance_testnet_auto.py",
    "futures-short": "scripts/run_binance_futures_testnet_short.py",
}
MAX_AGE_SECONDS = 180


def gate_identity(directory: Path) -> list[int]:
    with private_directory(directory) as fd:
        with private_read(fd, "entry.lock") as lock, private_read(fd, "mode") as mode:
            a, b = os.fstat(lock), os.fstat(mode)
            return [a.st_dev, a.st_ino, b.st_dev, b.st_ino, b.st_mtime_ns]


def publish_adoption(name: str, gate: MaintenanceGate) -> None:
    """Observation only; failure must never interfere with exit management."""
    if name not in ENGINES:
        return
    try:
        with gate.entry_permission() as mode:
            if mode not in {"NORMAL", "DRAIN"}:
                return
            identity = gate_identity(gate.directory)
            start = process_start(bounded_read(Path("/proc/self/stat"), 4096)).decode("ascii")
            payload = {
                "schema_version": 1, "pid": os.getpid(), "start": start,
                "mode": mode, "gate_identity": identity,
                "checked_at": datetime.now(UTC).isoformat(),
            }
            with private_directory(gate.directory) as dir_fd:
                fd, path = tempfile.mkstemp(prefix=".adoption-", dir=gate.directory)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        json.dump(payload, stream)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(Path(path).name, name + "-adoption.json",
                               src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                finally:
                    Path(path).unlink(missing_ok=True)
    except (OSError, ValueError, RuntimeError, NotImplementedError, RecursionError):
        return


def native_identity(
    root: Path, proc: Path, name: str, script: str, *, expected_tail: tuple[bytes, ...] = (),
) -> tuple[int, str]:
    raw = bounded_read(root / "runtime/pids" / (name + ".pid"), 32).strip()
    if not raw.isdigit() or not 1 < int(raw) <= 2**31 - 1:
        raise ValueError("invalid pid")
    pid = int(raw)
    directory = proc / str(pid)
    before = process_start(bounded_read(directory / "stat", 4096))
    args = bounded_read(directory / "cmdline").rstrip(b"\0").split(b"\0")
    executable = os.fsencode((directory / "exe").readlink())
    if not matches_process(args, root, script, executable=executable):
        raise ValueError("unexpected process")
    if expected_tail and tuple(args[-len(expected_tail):]) != expected_tail:
        raise ValueError("unexpected process arguments")
    if (directory / "cwd").resolve(strict=True) != root:
        raise ValueError("unexpected checkout")
    if before != process_start(bounded_read(directory / "stat", 4096)):
        raise ValueError("process changed")
    if raw != bounded_read(root / "runtime/pids" / (name + ".pid"), 32).strip():
        raise ValueError("pid changed")
    return pid, before.decode("ascii")


def adoption_status(
    root: Path, directory: Path, proc: Path, name: str, *, now: datetime,
) -> str:
    """Never equate a requested mode or an old log with live gate adoption."""
    if name not in ENGINES:
        return "UNVERIFIED"
    try:
        pid, start = native_identity(root, proc, name, ENGINES[name])
        with private_directory(directory) as dir_fd:
            with private_read(dir_fd, name + "-adoption.json") as fd:
                with os.fdopen(os.dup(fd), "rb") as stream:
                    raw = stream.read(4097)
        if len(raw) > 4096:
            return "UNVERIFIED"
        data: Any = json.loads(raw)
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
            return "UNVERIFIED"
        if data["schema_version"] != 1 or type(data.get("pid")) is not int:
            return "UNVERIFIED"
        if data["pid"] != pid or data.get("start") != start:
            return "UNVERIFIED"
        checked = timestamp(data.get("checked_at"))
        if checked is None or not 0 <= (now - checked).total_seconds() <= MAX_AGE_SECONDS:
            return "UNVERIFIED"
        identity = gate_identity(directory)
        if data.get("gate_identity") != identity:
            return "UNVERIFIED"
        with private_directory(directory) as dir_fd:
            with private_read(dir_fd, "mode") as fd:
                current = {b"DRAIN\n": "DRAIN", b"NORMAL\n": "NORMAL"}.get(os.read(fd, 32))
        if current is None or data.get("mode") != current or gate_identity(directory) != identity:
            return "UNVERIFIED"
        if native_identity(root, proc, name, ENGINES[name]) != (pid, start):
            return "UNVERIFIED"
        return "DRAIN_OBSERVED" if current == "DRAIN" else "NORMAL_OBSERVED"
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, NotImplementedError):
        return "UNVERIFIED"
