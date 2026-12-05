"""Native-host update preflight. Evidence is not permission to stop a process."""

from __future__ import annotations

import argparse
import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers, observe
from app.auto_trading.maintenance import GATE_DIR, POSITION_FILES, ROOT, MaintenanceGate, local_state
from app.auto_trading.runtime_adoption import ENGINES, adoption_status, native_identity
from app.integrations.hermes3d.runtime_operations import MAINTENANCE_COUNT_KEYS
from app.notifications.cutover import bounded_read

SCHEDULER = "scripts/run_phase562_termux_scheduler.py"
STATE_LIMIT = 16 * 1024 * 1024


def orphan_free(state_dir: Path) -> bool:
    """An ORPHANED or unreadable record must not be treated as flat."""
    try:
        for name in POSITION_FILES:
            rows = json.loads(bounded_read(state_dir / name, STATE_LIMIT))
            if not isinstance(rows, list):
                return False
            if any(
                not isinstance(row, dict) or row.get("status") not in {"OPEN", "TP_HIT", "SL_HIT", "CLOSED"}
                for row in rows
            ):
                return False
        return True
    except (OSError, ValueError, TypeError, RecursionError):
        return False


def research_observation(root: Path, proc: Path, lock: Path | None) -> str:
    """Point-in-time scheduler child/runner-lock observation, never a quiescence lock."""
    if lock is None or not lock.is_absolute():
        return "UNVERIFIED"
    try:
        if lock.parent.resolve(strict=True) != lock.parent or not lock.parent.is_dir():
            return "UNVERIFIED"
        pid, start = native_identity(root, proc, "phase562-scheduler", SCHEDULER)
        children = proc / str(pid) / "task" / str(pid) / "children"
        if bounded_read(children, 65536).strip():
            return "ACTIVE_CHILD"
        try:
            info = lock.lstat()
        except FileNotFoundError:
            pass
        else:
            return "ACTIVE_OR_STALE_LOCK" if stat.S_ISDIR(info.st_mode) else "UNVERIFIED"
        if native_identity(root, proc, "phase562-scheduler", SCHEDULER) != (pid, start):
            return "UNVERIFIED"
        if bounded_read(children, 65536).strip():
            return "ACTIVE_CHILD"
        try:
            lock.lstat()
        except FileNotFoundError:
            return "IDLE_OBSERVED"
        return "ACTIVE_OR_STALE_LOCK"
    except (OSError, ValueError, RuntimeError, RecursionError):
        return "UNVERIFIED"


def build_report(
    *, mode: str, exchange: dict[str, Any], local: dict[str, Any],
    orphaned_clear: bool, adoption: dict[str, str], research: str,
) -> dict[str, Any]:
    counts = {key: exchange.get(key) for key in MAINTENANCE_COUNT_KEYS}
    inventory = exchange.get("spot_btc_inventory")
    complete = all(type(value) is int and value >= 0 for value in counts.values())
    complete = complete and type(inventory) is bool
    adopted = all(adoption.get(name) == "DRAIN_OBSERVED" for name in ENGINES)
    blockers = []
    if mode != "DRAIN":
        blockers.append("DRAIN_NOT_CONFIRMED")
    if not adopted:
        blockers.append("RUNTIME_ADOPTION_UNVERIFIED")
    if not complete:
        blockers.append("EXCHANGE_UNVERIFIED")
    if any(type(value) is int and value > 0 for value in counts.values()):
        blockers.append("EXCHANGE_EXPOSURE_OR_ORDERS")
    if inventory is True:
        blockers.append("SPOT_INVENTORY_REVIEW_REQUIRED")
    if local.get("local_state_clear") is not True:
        blockers.append("LOCAL_STATE_NOT_CLEAR")
    if not orphaned_clear:
        blockers.append("ORPHANED_OR_UNREADABLE_POSITIONS")
    if research != "IDLE_OBSERVED":
        blockers.append("RESEARCH_ACTIVITY_OR_UNVERIFIED")
    # Even idle/adopted observations cannot exclude a new research job, exit,
    # manual/validation API order or a duplicate writer after this check.
    blockers.extend(["RESEARCH_QUIESCENCE_UNVERIFIED", "LIFECYCLE_HANDOFF_REQUIRED"])
    return {
        "schema_version": 1, "requested_mode": mode,
        "exchange_verified": complete, "exchange": exchange, "local": local,
        "orphaned_clear": orphaned_clear, "runtime_adoption": adoption,
        "runtime_adoption_verified": adopted and mode == "DRAIN",
        "research_observation": research, "research_job_verified": False,
        "readiness": "BLOCKED", "restart_authorized": False, "blockers": blockers,
    }


def preflight(root: Path, directory: Path, research_lock: Path | None) -> dict[str, Any]:
    started = datetime.now(UTC)
    exchange = observe(*configured_brokers())
    local = local_state(root / "state")
    gate = MaintenanceGate(directory)
    mode = gate.status()
    now = datetime.now(UTC)
    adoption = {
        name: adoption_status(root, directory, Path("/proc"), name, now=now)
        for name in ENGINES
    }
    result = build_report(
        mode=mode, exchange=exchange, local=local,
        orphaned_clear=orphan_free(root / "state"), adoption=adoption,
        research=research_observation(root, Path("/proc"), research_lock),
    )
    result.update(started_at=started.isoformat(), checked_at=datetime.now(UTC).isoformat())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight",))
    parser.add_argument("--research-lock", type=Path)
    args = parser.parse_args()
    try:
        result = preflight(ROOT, GATE_DIR, args.research_lock)
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, NotImplementedError):
        result = {
            "readiness": "BLOCKED", "restart_authorized": False,
            "blockers": ["PREFLIGHT_UNAVAILABLE"],
        }
    print(json.dumps(result, sort_keys=True))
    # A nonzero exit is mandatory until a guarded lifecycle transaction exists.
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
