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

from app.monitoring.runtime_health import SERVICES
from app.monitoring.runtime_recovery import COOLDOWN_SECONDS, MAX_ATTEMPTS, TARGETS, WINDOW_SECONDS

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


def runtime_operations(root: Path | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """Only fixed-name read-only opens; no marker/lock creation, probes or lifecycle calls."""
    root = root if root is not None else Path.home() / ".local/state/btc-hermes"
    now = now if now is not None else datetime.now(UTC)
    return {
        "schema_version": 1, "generated_at": now.isoformat(),
        "read_only": True, "trade_execution": False, "promotion_allowed": False,
        "health": section(root, "runtime-health", now, recovery=False),
        "recovery": section(root, "runtime-recovery", now, recovery=True),
    }
