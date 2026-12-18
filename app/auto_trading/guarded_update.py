"""Native-host update preflight. Evidence is not permission to stop a process."""

from __future__ import annotations

import argparse
import json
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers, observe
from app.auto_trading.guarded_spot_recovery import status as spot_recovery_status
from app.auto_trading.historical_orphan_integrity import inspect_positions
from app.auto_trading.legacy_futures_drain import report as futures_drain_report
from app.auto_trading.legacy_handoff import handoff_observation, inventory_review
from app.auto_trading.maintenance import GATE_DIR, ROOT, MaintenanceGate, local_state
from app.auto_trading.runtime_adoption import ENGINES, adoption_status, native_identity
from app.integrations.hermes3d.runtime_operations import MAINTENANCE_COUNT_KEYS
from app.notifications.cutover import bounded_read
from app.research.admission import ResearchAdmission
from app.research.cross_environment import scan as research_process_scan
from app.research.ownership import owner_report

SCHEDULER = "scripts/run_phase562_termux_scheduler.py"


def orphan_free(state_dir: Path) -> bool:
    """Compatibility wrapper; a valid historical quarantine is not an active orphan."""
    return inspect_positions(state_dir)["orphaned_clear"] is True


CONFIG_ISSUES = ("CONFIG_MISSING", "CONFIG_READ_FAILED", "CONFIG_SCOPE_MISMATCH")


def research_diagnostics(
    root: Path, proc: Path, lock: Path | None, *, config_issue: str | None = None,
) -> dict[str, str]:
    """Fixed reason codes, no paths or raw process/config data; never a quiescence proof."""
    def result(status: str, reason: str) -> dict[str, str]:
        return {"status": status, "reason": reason}

    if config_issue in CONFIG_ISSUES:
        return result("UNVERIFIED", config_issue)
    if lock is None:
        return result("UNVERIFIED", "LOCK_PATH_UNCONFIGURED")
    if not lock.is_absolute():
        return result("UNVERIFIED", "LOCK_PATH_NOT_ABSOLUTE")
    try:
        if lock.parent.resolve(strict=True) != lock.parent or not lock.parent.is_dir():
            return result("UNVERIFIED", "LOCK_PARENT_UNSAFE")
    except (OSError, ValueError, RuntimeError):
        return result("UNVERIFIED", "LOCK_PARENT_UNAVAILABLE")

    try:
        pid, start = native_identity(root, proc, "phase562-scheduler", SCHEDULER)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return result("UNVERIFIED", "SCHEDULER_IDENTITY_UNVERIFIED")
    children = proc / str(pid) / "task" / str(pid) / "children"

    def check_children() -> dict[str, str] | None:
        try:
            raw = bounded_read(children, 65536)
        except FileNotFoundError:
            return result("UNVERIFIED", "PROC_CHILDREN_UNAVAILABLE")
        except PermissionError:
            return result("UNVERIFIED", "PROC_CHILDREN_DENIED")
        except (OSError, ValueError):
            return result("UNVERIFIED", "PROC_CHILDREN_UNREADABLE")
        if raw.strip():
            if any(not part.isdigit() or len(part) > 10 or int(part) <= 1 for part in raw.split()):
                return result("UNVERIFIED", "PROC_CHILDREN_INVALID")
            return result("ACTIVE_CHILD", "SCHEDULER_CHILD_PRESENT")
        return None

    def check_lock() -> dict[str, str] | None:
        try:
            info = lock.lstat()
        except FileNotFoundError:
            # Do not infer absence if the parent disappeared during the observation.
            try:
                if lock.parent.resolve(strict=True) != lock.parent or not lock.parent.is_dir():
                    return result("UNVERIFIED", "LOCK_PARENT_UNSAFE")
            except (OSError, ValueError, RuntimeError):
                return result("UNVERIFIED", "LOCK_PARENT_UNAVAILABLE")
            return None
        except (OSError, ValueError):
            return result("UNVERIFIED", "LOCK_UNREADABLE")
        if stat.S_ISDIR(info.st_mode):
            return result("ACTIVE_OR_STALE_LOCK", "RUNNER_LOCK_PRESENT")
        return result("UNVERIFIED", "LOCK_TYPE_INVALID")

    # A visible runner lock blocks even if the kernel children interface is unavailable.
    lock_result = check_lock()
    if lock_result is not None:
        return lock_result
    child_result = check_children()
    if child_result is not None:
        return child_result
    try:
        if native_identity(root, proc, "phase562-scheduler", SCHEDULER) != (pid, start):
            return result("UNVERIFIED", "SCHEDULER_IDENTITY_CHANGED")
    except (OSError, ValueError, RuntimeError, RecursionError):
        return result("UNVERIFIED", "SCHEDULER_IDENTITY_CHANGED")
    return check_children() or check_lock() or result("IDLE_OBSERVED", "NO_CHILD_OR_LOCK_OBSERVED")


def research_observation(root: Path, proc: Path, lock: Path | None) -> str:
    """Preserve the Phase 5.9.0.6.3 observation contract."""
    return research_diagnostics(root, proc, lock)["status"]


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


def preflight(
    root: Path, directory: Path, research_lock: Path | None, *, config_issue: str | None = None,
) -> dict[str, Any]:
    started = datetime.now(UTC)
    spot, futures = configured_brokers()
    exchange = observe(spot, futures)
    inventory = inventory_review(spot)
    local = local_state(root / "state")
    gate = MaintenanceGate(directory)
    mode = gate.status()
    now = datetime.now(UTC)
    adoption = {
        name: adoption_status(root, directory, Path("/proc"), name, now=now)
        for name in ENGINES
    }
    integrity = inspect_positions(root / "state", now=now)
    research = research_diagnostics(root, Path("/proc"), research_lock, config_issue=config_issue)
    result = build_report(
        mode=mode, exchange=exchange, local=local,
        orphaned_clear=integrity["orphaned_clear"], adoption=adoption,
        research=research["status"],
    )
    result.update(
        position_integrity=integrity, research_diagnostics=research,
        research_admission=ResearchAdmission(root / "state" / "research-maintenance").report(),
        legacy_handoff=handoff_observation(root, Path("/proc")),
        spot_inventory_review=inventory,
        research_processes=research_process_scan(root),
        research_ownership=owner_report(MaintenanceGate(root / "state/research-maintenance"), root),
    )
    result["futures_drain"] = futures_drain_report(root, futures)
    recovery = spot_recovery_status(root)
    result["spot_recovery"] = recovery
    if recovery["pending"] or recovery["stage"] == "UNVERIFIED":
        result["blockers"].append("SPOT_RECOVERY_PENDING_OR_UNVERIFIED")
    result.update(started_at=started.isoformat(), checked_at=datetime.now(UTC).isoformat())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("preflight", "inspect"))
    parser.add_argument("--research-lock", type=Path)
    parser.add_argument("--config-issue", choices=CONFIG_ISSUES)
    args = parser.parse_args()
    try:
        if args.command == "inspect":
            result = {
                "position_integrity": inspect_positions(ROOT / "state"),
                "research_diagnostics": research_diagnostics(
                    ROOT, Path("/proc"), args.research_lock, config_issue=args.config_issue,
                ),
                "research_admission": ResearchAdmission(ROOT / "state" / "research-maintenance").report(),
                "legacy_handoff": handoff_observation(ROOT, Path("/proc")),
                "research_processes": research_process_scan(ROOT),
                "research_ownership": owner_report(
                    MaintenanceGate(ROOT / "state/research-maintenance"), ROOT,
                ),
                "spot_recovery": spot_recovery_status(ROOT),
                "readiness": "BLOCKED", "restart_authorized": False,
            }
        else:
            result = preflight(ROOT, GATE_DIR, args.research_lock, config_issue=args.config_issue)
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
