"""Explicit allow-list for the Hermes Agent research snapshot (no raw artifacts)."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = "hermes_agent_snapshot_v1"
SOURCE_SCHEMA = "research_operations_schema_v1"
MAX_BYTES = 2_000_000
MAX_AGE_SECONDS = 900
STATES = frozenset({
    "HEALTHY", "WAITING", "WARNING", "CRITICAL", "UNKNOWN", "INVALID", "MISSING",
    "FAILED", "FAIL", "PASS", "STALE", "DEGRADED", "NOT_CONFIGURED", "BLOCKED",
    "NOT_REGISTERED", "REJECTED", "ELIGIBLE_FOR_SHADOW_REVIEW", "LOCKED", "OBSERVED",
    "SUCCESS",
})


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _state(value: object) -> str:
    return value if isinstance(value, str) and value in STATES else "UNKNOWN"


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 1_000_000_000 else None


def _boolean(value: object) -> bool | None:
    return value if type(value) is bool else None


def project(raw: object) -> dict[str, object]:
    """Only bounded scalar fields; never forward text, paths, IDs, or raw rows."""
    source = _object(raw)
    if (
        source.get("schema_version") != SOURCE_SCHEMA
        or source.get("research_only") is not True
        or source.get("read_only") is not True
        or source.get("trade_execution") is not False
        or source.get("production_mutation") is not False
    ):
        raise ValueError("unsupported or unsafe research source")
    oos = _object(source.get("forward_oos"))
    signals = _object(oos.get("signals"))
    integrity = _object(source.get("integrity"))
    candidate = _object(source.get("candidate_v2"))
    gate = _object(source.get("portfolio_promotion_gate"))
    shadow = _object(source.get("shadow_trading"))
    for section in (gate, shadow):
        absent_unconfigured = "trade_execution" not in section and section.get("state") == "NOT_CONFIGURED"
        if section.get("trade_execution") is not False and not absent_unconfigured:
            raise ValueError("unsafe gate or shadow source")
        if section.get("promotion_allowed") is not False:
            raise ValueError("unexpected promotion authority")
    return {
        "schema_version": SOURCE_SCHEMA,
        "research_only": True,
        "read_only": True,
        "trade_execution": False,
        "production_mutation": False,
        "operational_state": _state(source.get("operational_state")),
        "forward_oos": {
            "signals": {
                "current": _count(signals.get("current")), "required": _count(signals.get("required")),
            },
            "evidence_ready": _boolean(oos.get("evidence_ready")),
            "operational_state": _state(oos.get("operational_state")),
        },
        "integrity": {"operational_state": _state(integrity.get("operational_state")),
                      "integrity_ok": _boolean(integrity.get("integrity_ok"))},
        "candidate_v2": {"operational_state": _state(candidate.get("operational_state"))},
        "portfolio_promotion_gate": {
            "state": _state(gate.get("state")),
            "observed_hours": _count(gate.get("observed_hours")),
            "required_hours": _count(gate.get("required_hours")),
            "shadow_review_eligible": _boolean(gate.get("shadow_review_eligible")),
            "trade_execution": False,
            "promotion_allowed": False,
        },
        "shadow_trading": {
            "state": _state(shadow.get("state")),
            "observed_hours": _count(shadow.get("observed_hours")),
            "missing_hours": _count(shadow.get("missing_hours")),
            "reference_entries": _count(shadow.get("reference_entries")),
            "accepted_entries": _count(shadow.get("accepted_entries")),
            "filtered_entries": _count(shadow.get("filtered_entries")),
            "trade_execution": False,
            "promotion_allowed": False,
        },
    }


def envelope(raw: object, *, now: datetime) -> dict[str, object]:
    return {
        "schema_version": SCHEMA,
        "captured_at": now.astimezone(UTC).isoformat(),
        "data": project(raw),
    }


def decode_snapshot(raw: bytes, *, now: datetime | None = None) -> dict[str, object]:
    """Decode already bounded input; capture time does not attest source freshness."""
    current = now or datetime.now(UTC)
    result: dict[str, object] = {
        "schema_version": SCHEMA,
        "read_only": True,
        "advisory_only": True,
        "trade_execution": False,
        "promotion_allowed": False,
    }
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError("oversized snapshot")
        payload = _object(json.loads(raw))
        if payload.get("schema_version") != SCHEMA:
            raise ValueError("invalid snapshot schema")
        stamp = datetime.fromisoformat(str(payload["captured_at"]))
        if stamp.tzinfo is None:
            raise ValueError("missing timezone")
        age = (current - stamp).total_seconds()
        if age < 0:
            raise ValueError("future snapshot")
        result["captured_at"] = stamp.astimezone(UTC).isoformat()
        result["snapshot_age_seconds"] = int(age)
        if age > MAX_AGE_SECONDS:
            return {**result, "status": "STALE"}
        return {**result, "status": "AVAILABLE", "data": project(payload.get("data"))}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return {**result, "status": "INVALID"}


def read_snapshot(path: Path, *, now: datetime | None = None) -> dict[str, object]:
    """Read the operator-selected path for the existing isolated bridge."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return snapshot_unavailable("MISSING")
    except OSError:
        return snapshot_unavailable("INVALID")
    return decode_snapshot(raw, now=now)


def snapshot_unavailable(status: str) -> dict[str, object]:
    return {
        "schema_version": SCHEMA, "read_only": True, "advisory_only": True,
        "trade_execution": False, "promotion_allowed": False, "status": status,
    }
