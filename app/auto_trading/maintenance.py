"""Host-only persistent entry interlock; never stops an exit or a runtime process."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from app.auto_trading.state_store import AutoTradeStateStore

ROOT = Path(__file__).resolve().parents[2]
GATE_DIR = ROOT / "state" / "maintenance"
HANDOFF_PENDING = "handoff.pending"
SPOT_RECOVERY_PENDING = "spot-recovery.pending"
POSITION_FILES = (
    "binance-testnet-positions.json",
    "binance-futures-testnet-short-positions.json",
)
ATTEMPT_FILES = (
    "binance-testnet-auto-baseline.json",
    "binance-testnet-auto-triple-ema.json",
    "binance-futures-testnet-short-auto.json",
)


class MaintenanceGate:
    """One shared lock for entry transactions and operator mode changes."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _validate_directory(self) -> None:
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("unsafe maintenance directory")

    def _open_private(self, name: str, flags: int) -> int:
        fd = os.open(self.directory / name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077
            ):
                raise ValueError("unsafe maintenance file")
        except BaseException:
            os.close(fd)
            raise
        return fd

    @contextmanager
    def _lock(self, *, initialize: bool = False) -> Iterator[None]:
        if initialize:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._validate_directory()
        flags = os.O_RDWR | (os.O_CREAT if initialize else 0)
        fd = self._open_private("entry.lock", flags)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def _read_mode(self) -> str:
        fd = self._open_private("mode", os.O_RDONLY)
        try:
            value = os.read(fd, 32)
        finally:
            os.close(fd)
        if value == b"NORMAL\n":
            return "NORMAL"
        if value == b"DRAIN\n":
            return "DRAIN"
        raise ValueError("invalid maintenance mode")

    def _write_mode(self, mode: str) -> None:
        # Replace the mode only; the lock inode must never be replaced.
        fd, name = tempfile.mkstemp(prefix=".mode-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write((mode + "\n").encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.directory / "mode")
            dir_fd = os.open(self.directory, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        finally:
            Path(name).unlink(missing_ok=True)

    def enable(self) -> None:
        """Initialize or set DRAIN, only after any admitted entry has finished."""
        with self._lock(initialize=True):
            try:
                self._read_mode()
            except FileNotFoundError:
                pass
            self._write_mode("DRAIN")

    def resume(self) -> None:
        """Explicit operator action; never infer permission from position counts."""
        with self._lock():
            self._read_mode()
            for name in (HANDOFF_PENDING, SPOT_RECOVERY_PENDING):
                try:
                    pending_fd = self._open_private(name, os.O_RDONLY)
                except FileNotFoundError:
                    continue
                os.close(pending_fd)
                raise ValueError("offline handoff or Spot recovery pending operator review")
            self._write_mode("NORMAL")

    def status(self) -> str:
        with self.entry_permission() as mode:
            return mode

    @contextmanager
    def entry_permission(self) -> Iterator[str]:
        # Catch only acquisition/read errors, never exceptions from the order body.
        with ExitStack() as stack:
            try:
                stack.enter_context(self._lock())
            except BlockingIOError:
                yield "BUSY"
                return
            except (OSError, ValueError):
                yield "UNAVAILABLE"
                return
            try:
                mode = self._read_mode()
                if mode == "NORMAL":
                    try:
                        (self.directory / SPOT_RECOVERY_PENDING).lstat()
                    except FileNotFoundError:
                        pass
                    else:
                        mode = "UNAVAILABLE"
            except (OSError, ValueError):
                mode = "UNAVAILABLE"
            yield mode


def local_state(state_dir: Path) -> dict[str, Any]:
    """Read default native stores only; missing files never imply flat exposure."""
    positions: dict[str, Any] = {}
    attempts: dict[str, Any] = {}
    for name in POSITION_FILES:
        path = state_dir / name
        try:
            if not path.is_file():
                raise ValueError("missing state")
            rows = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError("invalid position store")
            statuses = {row.get("status") for row in rows}
            if not statuses <= {"OPEN", "TP_HIT", "SL_HIT", "CLOSED", "ORPHANED"}:
                raise ValueError("unknown position status")
            positions[name] = {
                "unresolved": sum(row.get("status") in {"OPEN", "TP_HIT", "SL_HIT"} for row in rows),
                "closed_reconciliation_unconfirmed": sum(
                    row.get("status") == "CLOSED" and row.get("reconciliation_status") != "RECONCILED"
                    for row in rows
                ),
            }
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            positions[name] = {"unverified": True}
    for name in ATTEMPT_FILES:
        path = state_dir / name
        try:
            if not path.is_file():
                raise ValueError("missing state")
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict) or not {"halted", "order_attempt"} <= state.keys():
                raise ValueError("invalid attempt store")
            attempt = state["order_attempt"]
            status = "NONE" if attempt is None else attempt.get("status")
            if status not in {"NONE", "FINALIZED", *AutoTradeStateStore.ACTIVE_ATTEMPT_STATES}:
                raise ValueError("unknown attempt status")
            if type(state.get("halted")) is not bool:
                raise ValueError("invalid halt state")
            attempts[name] = {"halted": state["halted"], "attempt": status}
        except (OSError, ValueError, TypeError, AttributeError):
            attempts[name] = {"unverified": True}
    clear = all(
        row.get("unresolved") == 0 and row.get("closed_reconciliation_unconfirmed") == 0
        for row in positions.values()
    ) and all(
        row.get("halted") is False and row.get("attempt") in {"NONE", "FINALIZED"}
        for row in attempts.values()
    )
    return {"positions": positions, "attempts": attempts, "local_state_clear": clear}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("enable", "status", "resume"))
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    gate = MaintenanceGate(GATE_DIR)
    if args.command == "resume" and args.confirm != "RESUME_AUTO_ENTRIES":
        parser.error("resume requires --confirm RESUME_AUTO_ENTRIES")
    try:
        if args.command == "enable":
            gate.enable()
        elif args.command == "resume":
            gate.resume()
    except BlockingIOError:
        print(json.dumps({"result": "BUSY", "mode_change_confirmed": False}))
        return 1
    except (OSError, ValueError):
        print(json.dumps({"result": "UNAVAILABLE", "mode_change_confirmed": False}))
        return 1
    mode = gate.status()
    report = local_state(ROOT / "state")
    report.update({"mode": mode, "exchange_verified": False, "restart_authorized": False})
    print(json.dumps(report, sort_keys=True))
    expected = {"enable": "DRAIN", "resume": "NORMAL"}.get(args.command)
    return 0 if mode in {"NORMAL", "DRAIN"} and (expected is None or mode == expected) else 1


if __name__ == "__main__":
    raise SystemExit(main())
