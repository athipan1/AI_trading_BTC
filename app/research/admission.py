"""Persistent research admission fence, independent of the trading entry gate.

A lease covers the managed daily runner (including its subprocess). Pausing
does not kill a job. This does not fence older in-flight or unmanaged writers.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import HANDOFF_PENDING, ROOT, SPOT_RECOVERY_PENDING, MaintenanceGate
from app.research.ownership import (
    inherited_owner,
    owner_report,
    policy,
    retirement_phase,
    runner_allowed,
    scheduler_allowed,
)

RESEARCH_GATE_DIR = ROOT / "state" / "research-maintenance"
DEFERRED = 75
LEASE = "job.lock"
PIPELINE = "scripts/run_phase562_daily_pipeline.sh"


class ResearchAdmission(MaintenanceGate):
    """Reuse private-file and atomic-mode rules, with a separate job lease."""

    def _initialize(self) -> None:
        # Only a newly created directory may default to NORMAL. A partial
        # initialization or lost mode in an existing directory fails closed.
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.directory.mkdir(mode=0o700)
        except FileExistsError:
            return
        with self._lock(initialize=True):
            fd = self._open_private(LEASE, os.O_RDWR | os.O_CREAT)
            os.close(fd)
            try:
                self._read_mode()
            except FileNotFoundError:
                self._write_mode("NORMAL")

    def pause(self) -> None:
        # Control lock is short-lived and distinct from the active job lease.
        with self._lock(initialize=True):
            fd = self._open_private(LEASE, os.O_RDWR | os.O_CREAT)
            os.close(fd)
            try:
                self._read_mode()
            except FileNotFoundError:
                pass
            self._write_mode("DRAIN")

    def resume(self) -> None:
        with self._lock():
            self._read_mode()
            for name in (HANDOFF_PENDING, SPOT_RECOVERY_PENDING):
                try:
                    (self.directory.parent / "maintenance" / name).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("offline handoff or Spot recovery pending operator review")
            fd = self._open_private(LEASE, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                phase, mode = retirement_phase(self), policy(self)
                if phase not in ("NONE", "ACCEPTED") or (phase == "ACCEPTED" and mode != "PROOT_ONLY"):
                    raise ValueError("research retirement pending acceptance")
                if mode != "LEGACY" and (
                    mode != "PROOT_ONLY" or not owner_report(self, ROOT)["owner_observed"]
                ):
                    raise ValueError("research ownership unverified")
                self._write_mode("NORMAL")
            finally:
                os.close(fd)

    @contextmanager
    def admit(self) -> Iterator[int | None]:
        """Acquire under control lock; hold job lease until the runner returns."""
        fd = None
        try:
            try:
                self._initialize()
                with self._lock():
                    if self._read_mode() == "NORMAL" and runner_allowed(self):
                        try:
                            (self.directory.parent / "maintenance" / SPOT_RECOVERY_PENDING).lstat()
                        except FileNotFoundError:
                            pass
                        else:
                            raise ValueError("Spot recovery pending")
                        fd = self._open_private(LEASE, os.O_RDWR)
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except OSError:
                            os.close(fd)
                            fd = None
            except (OSError, ValueError, NotImplementedError):
                if fd is not None:
                    os.close(fd)
                    fd = None
            yield fd
        finally:
            if fd is not None:
                # Do not LOCK_UN: the child may still hold the inherited OFD.
                os.close(fd)

    @contextmanager
    def scheduler_descriptor(self, *, bootstrap: bool = False) -> Iterator[int | None]:
        """Lifetime singleton descriptor, shareable only with its admitted runner."""
        fd = None
        try:
            try:
                self._initialize()
                with self._lock():
                    self._read_mode()
                    if not scheduler_allowed(self, bootstrap=bootstrap):
                        raise ValueError("scheduler ownership denied")
                    fd = self._open_private("scheduler.lock", os.O_RDWR | os.O_CREAT)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, ValueError, NotImplementedError):
                if fd is not None:
                    os.close(fd)
                    fd = None
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    @contextmanager
    def scheduler_lease(self) -> Iterator[bool]:
        """Compatibility interface for unconfigured ownership."""
        with self.scheduler_descriptor() as fd:
            yield fd is not None

    def report(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "requested_mode": "UNAVAILABLE", "managed_job": "UNVERIFIED",
            "managed_admission_quiesced": False, "all_research_writers_verified": False,
            "restart_authorized": False,
        }
        try:
            with self._lock():
                mode = self._read_mode()
                fd = self._open_private(LEASE, os.O_RDWR)
                try:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        activity = "IDLE"
                    except BlockingIOError:
                        activity = "RUNNING"
                    result.update(
                        requested_mode=mode, managed_job=activity,
                        managed_admission_quiesced=mode == "DRAIN" and activity == "IDLE",
                    )
                finally:
                    os.close(fd)
        except (OSError, ValueError, NotImplementedError):
            pass
        return result


def configured_scope_allowed(gate: ResearchAdmission, root: Path) -> bool:
    if retirement_phase(gate) == "ACCEPTED":
        from app.research.retirement import runner_scope_matches

        return runner_scope_matches(gate, root)
    return retirement_phase(gate) == "NONE"


def run_daily(gate: ResearchAdmission, root: Path) -> int:
    """Run the existing pipeline only after admission. No generic command dispatch."""
    with gate.admit() as fd:
        if fd is None:
            print("RESEARCH_DEFERRED: gate paused, busy or unavailable")
            return DEFERRED
        if not configured_scope_allowed(gate, root):
            return DEFERRED
        env = {**os.environ, "BTC_RESEARCH_LEASE_FD": str(fd)}
        descriptors = (fd,)
        if policy(gate) == "PROOT_ONLY":
            owner = inherited_owner(gate)
            if owner is None:
                return DEFERRED
            descriptors = (fd, owner)
        completed = subprocess.run(
            ["bash", str(root / PIPELINE)], cwd=root, env=env, pass_fds=descriptors, check=False,
        )
        return completed.returncode if completed.returncode >= 0 else 128 - completed.returncode


def check_inherited_lease(gate: ResearchAdmission) -> bool:
    """Accidental direct invocation guard, not an adversarial same-UID boundary."""
    try:
        raw = os.environ.get("BTC_RESEARCH_LEASE_FD", "")
        if not raw.isascii() or not raw.isdigit() or len(raw) > 9 or int(raw) < 3:
            return False
        gate._validate_directory()
        info = os.fstat(int(raw))
        fd = gate._open_private(LEASE, os.O_RDWR)
        try:
            expected = os.fstat(fd)
            if (info.st_dev, info.st_ino) != (expected.st_dev, expected.st_ino):
                return False
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
        finally:
            os.close(fd)
    except (OSError, ValueError, NotImplementedError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("pause", "resume", "status", "run", "check-lease"))
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    gate = ResearchAdmission(RESEARCH_GATE_DIR)
    try:
        if args.command == "run":
            return run_daily(gate, ROOT)
        if args.command == "check-lease":
            return 0 if (
                runner_allowed(gate) and configured_scope_allowed(gate, ROOT) and check_inherited_lease(gate)
            ) else 1
        if args.command == "pause":
            gate.pause()
        elif args.command == "resume":
            if args.confirm != "RESUME_RESEARCH":
                parser.error("resume requires --confirm RESUME_RESEARCH")
            gate.resume()
        report = gate.report()
    except (OSError, ValueError, NotImplementedError):
        report = {
            "requested_mode": "UNAVAILABLE", "managed_job": "UNVERIFIED",
            "managed_admission_quiesced": False, "all_research_writers_verified": False,
            "restart_authorized": False,
        }
    print(json.dumps(report, sort_keys=True))
    expected = {"pause": "DRAIN", "resume": "NORMAL"}.get(args.command)
    return 0 if report["requested_mode"] in {"NORMAL", "DRAIN"} and (
        expected is None or report["requested_mode"] == expected
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
