"""Read-only, bounded projection of the trusted host operations journals."""
from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import ATTEMPT_FILES, GATE_DIR, POSITION_FILES, MaintenanceGate
from app.monitoring.runtime_health import SERVICES
from app.monitoring.runtime_recovery import COOLDOWN_SECONDS, MAX_ATTEMPTS, TARGETS, WINDOW_SECONDS
from app.research.ownership import heartbeat_observation, retirement_phase

MAX_BYTES = 262144
HISTORY_LIMIT = 20
FRESH_SECONDS = 180
HEALTH_STATES = frozenset({
    "HEALTHY", "DISABLED", "INVALID_PID", "PID_IDENTITY_MISMATCH", "STOPPED", "UNKNOWN",
    "LOG_STALE", "LOG_UNAVAILABLE", "LOG_INCOMPLETE", "ENGINE_ATTENTION",
    "HTTP_UNHEALTHY", "HTTP_UNAVAILABLE", "EXPORTER_UNHEALTHY", "CLIENT_UNHEALTHY",
})
TARGET_STATES = frozenset({
    "NOT_REQUESTED", "LEASE_ACTIVE", "REQUESTED_DEAD", "UNKNOWN",
    "CLOCK_UNCERTAIN", "CONTROL_UNAVAILABLE",
})
DELIVERY = frozenset({
    "CONFIRMED", "UNCONFIRMED", "NOT_CONFIGURED", "NOT_APPLICABLE", "ATTEMPTING", "PENDING",
})
RESULTS = DELIVERY | {"START_ACCEPTED", "START_REFUSED", "START_FAILED", "RESET"}
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK


@contextmanager
def private_directory(path: str | Path, *, parent: int | None = None) -> Iterator[int]:
    fd = os.open(path, DIR_FLAGS, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("private operations directory required")
        yield fd
    finally:
        os.close(fd)


@contextmanager
def private_read(directory: int, name: str) -> Iterator[int]:
    fd = os.open(name, FILE_FLAGS, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1
        ):
            raise PermissionError("private operations file required")
        yield fd
    finally:
        os.close(fd)


def marker(directory: int, name: str) -> bool:
    try:
        with private_read(directory, name):
            return True
    except FileNotFoundError:
        return False


def state_file(directory: int) -> dict[str, Any]:
    try:
        with private_read(directory, "incidents.json") as fd:
            with os.fdopen(os.dup(fd), "rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {}
    if len(raw) > MAX_BYTES:
        raise ValueError("operations state oversized")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("invalid operations state")
    return value


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def iso(value: object) -> str | None:
    stamp = timestamp(value)
    return stamp.isoformat() if stamp is not None else None


def enum(value: object, allowed: frozenset[str] | set[str] | tuple[str, ...]) -> str:
    return value if isinstance(value, str) and value in allowed else "UNKNOWN"


def number(value: object, maximum: int = 2**53 - 1) -> int | None:
    return value if type(value) is int and 0 <= value <= maximum else None


def mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def events(state: dict[str, Any], *, recovery: bool) -> list[dict[str, Any]]:
    history = state.get("history")
    if not isinstance(history, list):
        return []
    output = []
    for item in history[-HISTORY_LIMIT:]:
        row = mapping(item)
        name = enum(row.get("service"), TARGETS if recovery else SERVICES)
        kind = enum(
            row.get("kind"),
            {"START_ATTEMPT", "ESCALATION", "OPERATOR_RESET"} if recovery
            else {"INCIDENT", "RECOVERY", "DISABLED"},
        )
        stamp = iso(row.get("at"))
        if name == "UNKNOWN" or kind == "UNKNOWN" or stamp is None:
            continue
        event = {"service": name, "kind": kind, "at": stamp}
        if recovery:
            event["result"] = enum(row.get("result"), RESULTS)
        else:
            event.update(
                id=number(row.get("id")),
                reason=enum(row.get("reason"), HEALTH_STATES),
                delivery=enum(row.get("delivery"), DELIVERY),
                duration_seconds=number(row.get("duration_seconds")),
            )
        output.append(event)
    return output


def service_rows(state: dict[str, Any]) -> list[dict[str, Any]]:
    rows = mapping(state.get("services"))
    output = []
    for name in SERVICES:
        row = mapping(rows.get(name))
        incident = mapping(row.get("incident"))
        incident_id = number(incident.get("id"))
        observed = enum(row.get("observed"), HEALTH_STATES)
        output.append({
            "service": name, "observed": observed,
            "incident_id": incident_id, "incident_at": iso(incident.get("at")),
            "bad": number(row.get("bad"), 2), "good": number(row.get("good"), 2),
        })
    return output


def target_rows(state: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    rows = mapping(state.get("targets"))
    output = []
    for name in TARGETS:
        row = mapping(rows.get(name))
        values = row.get("attempts")
        attempts = (
            [timestamp(value) for value in values]
            if isinstance(values, list) and len(values) <= 200 else None
        )
        valid = attempts is not None and all(value is not None and value <= now for value in attempts)
        recent = sorted(
            value for value in (attempts or [])
            if value is not None and 0 <= (now - value).total_seconds() < WINDOW_SECONDS
        )
        output.append({
            "service": name, "observed": enum(row.get("observed"), TARGET_STATES),
            "latched": row["latched"] if type(row.get("latched")) is bool else None,
            "attempts_in_window": len(recent) if valid else None,
            "max_attempts": MAX_ATTEMPTS,
            "cooldown_remaining_seconds": (
                max(0, math.ceil(COOLDOWN_SECONDS - (now - recent[-1]).total_seconds()))
                if valid and recent else 0 if valid else None
            ),
            "last_attempt_at": recent[-1].isoformat() if valid and recent else None,
            "clock_or_budget_uncertain": not valid,
        })
    return output


def section(root: Path, name: str, now: datetime, *, recovery: bool) -> dict[str, Any]:
    state: dict[str, Any] = {}
    enabled = requested = None
    try:
        with private_directory(root) as parent, private_directory(name, parent=parent) as directory:
            enabled = marker(directory, "enabled")
            requested = marker(directory, "run")
            state = state_file(directory)
        checked = timestamp(state.get("checked_at"))
        age = math.floor((now - checked).total_seconds()) if checked is not None else None
        if not enabled:
            freshness = "DISABLED"
        elif not requested:
            freshness = "STOPPED_REQUESTED"
        elif checked is None:
            freshness = "WAITING_FOR_CHECK" if not state else "UNAVAILABLE"
        elif age is not None and 0 <= age <= FRESH_SECONDS:
            freshness = "FRESH"
        else:
            freshness = "STALE"
    except FileNotFoundError:
        freshness, checked, age = "NOT_CONFIGURED", None, None
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        freshness, checked, age = "UNAVAILABLE", None, None
        state = {}
        enabled = requested = None
    rows = target_rows(state, now) if recovery else service_rows(state)
    result: dict[str, Any] = {
        "freshness": freshness, "enabled": enabled, "run_requested": requested,
        "checked_at": checked.isoformat() if checked else None, "check_age_seconds": age,
        "history": events(state, recovery=recovery),
    }
    if recovery:
        result["targets"] = rows
        result["policy"] = {
            "cooldown_seconds": COOLDOWN_SECONDS, "window_seconds": WINDOW_SECONDS,
            "max_attempts": MAX_ATTEMPTS,
        }
    else:
        complete = freshness == "FRESH" and all(row["observed"] != "UNKNOWN" for row in rows)
        result["services"] = rows
        result["summary"] = {
            "total": len(SERVICES),
            "healthy": sum(row["observed"] == "HEALTHY" for row in rows) if complete else None,
            "active_incidents": sum(row["incident_id"] is not None for row in rows) if complete else None,
        }
    return result


MAINTENANCE_EVIDENCE = "exchange-readiness.json"
MAINTENANCE_MAX_BYTES = 8192
MAINTENANCE_MAX_AGE = 120
MAINTENANCE_COUNT_KEYS = (
    "spot_open_orders", "spot_open_lists", "futures_positions",
    "futures_open_orders", "futures_algo_orders",
)


def maintenance_readiness(directory: Path, now: datetime) -> dict[str, Any]:
    """Project fixed fields only; no exchange calls, locks or lifecycle actions."""
    mode = "UNKNOWN"
    freshness = "NOT_CONFIGURED"
    started = checked = None
    evidence: dict[str, Any] = {}
    try:
        with private_directory(directory) as fd:
            with private_read(fd, "entry.lock"):
                pass
            with private_read(fd, "mode") as mode_fd:
                mode = {b"DRAIN\n": "DRAIN", b"NORMAL\n": "NORMAL"}.get(
                    os.read(mode_fd, 32), "UNKNOWN",
                )
            with private_read(fd, MAINTENANCE_EVIDENCE) as source:
                with os.fdopen(os.dup(source), "rb") as stream:
                    raw = stream.read(MAINTENANCE_MAX_BYTES + 1)
            if len(raw) > MAINTENANCE_MAX_BYTES:
                raise ValueError("oversized evidence")
            evidence = json.loads(raw)
            if not isinstance(evidence, dict) or type(evidence.get("schema_version")) is not int:
                raise ValueError("invalid evidence")
            if evidence["schema_version"] != 1:
                raise ValueError("unsupported evidence")
            started = timestamp(evidence.get("started_at"))
            checked = timestamp(evidence.get("checked_at"))
            if started is None or checked is None:
                raise ValueError("invalid timestamps")
            freshness = "FRESH" if (
                started <= checked <= now and (now - started).total_seconds() <= MAINTENANCE_MAX_AGE
            ) else "STALE"
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        freshness = "UNAVAILABLE"
        evidence = {}
        started = checked = None
    exchange = mapping(evidence.get("exchange")) if freshness == "FRESH" else {}
    counts = {key: number(exchange.get(key), 10000) for key in MAINTENANCE_COUNT_KEYS}
    inventory = exchange.get("spot_btc_inventory")
    inventory = inventory if type(inventory) is bool else None
    verified = all(value is not None for value in (*counts.values(), inventory))
    local = mapping(evidence.get("local")) if freshness == "FRESH" else {}
    positions = mapping(local.get("positions"))
    attempts = mapping(local.get("attempts"))
    local_positions = {
        name: {
            "unresolved": number(mapping(positions.get(name)).get("unresolved")),
            "closed_reconciliation_unconfirmed": number(
                mapping(positions.get(name)).get("closed_reconciliation_unconfirmed"),
            ),
        }
        for name in POSITION_FILES
    }
    local_attempts = {
        name: {
            "attempt": enum(mapping(attempts.get(name)).get("attempt"),
                            {"NONE", "FINALIZED", "SUBMITTING", "ACKED", "UNCERTAIN"}),
            "halted": (
                mapping(attempts.get(name))["halted"]
                if type(mapping(attempts.get(name)).get("halted")) is bool else None
            ),
        }
        for name in ATTEMPT_FILES
    }
    local_clear = all(
        row["unresolved"] == 0 and row["closed_reconciliation_unconfirmed"] == 0
        for row in local_positions.values()
    ) and all(
        row["halted"] is False and row["attempt"] in {"NONE", "FINALIZED"}
        for row in local_attempts.values()
    )
    reasons = []
    if mode != "DRAIN":
        reasons.append("DRAIN_NOT_REQUESTED")
    if not verified:
        reasons.append("EXCHANGE_EVIDENCE_INCOMPLETE")
    if any(value is not None and value > 0 for value in counts.values()):
        reasons.append("EXCHANGE_EXPOSURE_OR_ORDERS")
    if inventory is True:
        reasons.append("SPOT_BTC_INVENTORY_PRESENT")
    if not local_clear:
        reasons.append("LOCAL_STATE_NOT_CLEAR")
    futures_local = local_positions[POSITION_FILES[1]]["unresolved"]
    if futures_local is not None and counts["futures_positions"] is not None:
        if futures_local != counts["futures_positions"]:
            reasons.append("FUTURES_COUNT_MISMATCH")
    reasons.extend(["RUNTIME_ADOPTION_UNVERIFIED", "RESEARCH_JOB_UNVERIFIED", "OPERATOR_REVIEW_REQUIRED"])
    return {
        "requested_mode": mode, "freshness": freshness,
        "started_at": started.isoformat() if started else None,
        "checked_at": checked.isoformat() if checked else None,
        "exchange_verified": verified,
        "exchange": {**counts, "spot_btc_inventory": inventory},
        "local_positions": local_positions, "local_attempts": local_attempts,
        "local_state_clear": local_clear,
        "runtime_adoption_verified": False, "research_job_verified": False,
        "readiness": "BLOCKED", "restart_authorized": False,
        "blockers": reasons,
    }


def runtime_operations(
    root: Path | None = None, *, now: datetime | None = None, maintenance_dir: Path | None = None,
) -> dict[str, Any]:
    """Only fixed-name read-only opens; no marker/lock creation, probes or lifecycle calls."""
    root = root if root is not None else Path.home() / ".local/state/btc-hermes"
    now = now if now is not None else datetime.now(UTC)
    gate = maintenance_dir if maintenance_dir is not None else GATE_DIR
    research_gate = MaintenanceGate(gate.parent / "research-maintenance")
    ownership = heartbeat_observation(research_gate, now)
    return {
        "schema_version": 1, "generated_at": now.isoformat(),
        "research_ownership": {
            "policy": ownership["policy"], "heartbeat": ownership["heartbeat"],
            "heartbeat_at": ownership.get("heartbeat_at"), "live_owner_verified": False,
            "retirement_phase": retirement_phase(research_gate),
        },
        "read_only": True, "trade_execution": False, "promotion_allowed": False,
        "maintenance": maintenance_readiness(
            maintenance_dir if maintenance_dir is not None else GATE_DIR, now,
        ),
        "health": section(root, "runtime-health", now, recovery=False),
        "recovery": section(root, "runtime-recovery", now, recovery=True),
    }
