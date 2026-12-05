from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.integrations.hermes3d.router import build_hermes3d_router
from app.integrations.hermes3d.runtime_operations import runtime_operations
from app.monitoring.runtime_health import SERVICES
from app.monitoring.runtime_recovery import TARGETS

NOW = datetime(2026, 12, 5, tzinfo=UTC)
SECRET = "never-expose-this-test-secret"
REPO = Path(__file__).resolve().parents[1]
OVERLAY = REPO / "deploy/hermes3d/overlay/src"


def write(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)


def source(root: Path, name: str, payload: dict[str, Any]) -> Path:
    directory = root / name
    directory.mkdir(mode=0o700)
    for marker in ("enabled", "run"):
        (directory / marker).touch(mode=0o600)
    write(directory / "incidents.json", payload)
    return directory


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    return root


def health_state() -> dict[str, Any]:
    return {
        "checked_at": (NOW - timedelta(seconds=20)).isoformat(),
        "services": {
            name: {"observed": "HEALTHY", "good": 2, "bad": 0, "incident": None}
            for name in SERVICES
        },
        "history": [],
    }


def recovery_state() -> dict[str, Any]:
    return {
        "checked_at": (NOW - timedelta(seconds=10)).isoformat(),
        "targets": {
            name: {"observed": "LEASE_ACTIVE", "bad": 0, "latched": False, "attempts": []}
            for name in TARGETS
        },
        "history": [],
    }


def test_fresh_summary_history_and_rolling_budget_are_read_only(root: Path) -> None:
    health = health_state()
    health["services"]["trusted-exporter"] = {
        "observed": "EXPORTER_UNHEALTHY", "good": 0, "bad": 2,
        "incident": {"id": 1, "at": NOW.isoformat()},
    }
    health["history"] = [{
        "id": 1, "service": "trusted-exporter", "kind": "INCIDENT",
        "at": NOW.isoformat(), "delivery": "CONFIRMED", "reason": "EXPORTER_UNHEALTHY",
    }]
    recovery = recovery_state()
    recovery["targets"]["trusted-exporter"]["attempts"] = [
        (NOW - timedelta(seconds=3700)).isoformat(),
        (NOW - timedelta(seconds=60)).isoformat(),
    ]
    recovery["history"] = [{
        "service": "trusted-exporter", "kind": "START_ATTEMPT",
        "at": NOW.isoformat(), "result": "START_ACCEPTED",
    }]
    source(root, "runtime-health", health)
    source(root, "runtime-recovery", recovery)
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    result = runtime_operations(root, now=NOW)
    assert result["health"]["freshness"] == "FRESH"
    assert result["health"]["summary"] == {"total": 10, "healthy": 9, "active_incidents": 1}
    assert result["health"]["history"][0]["delivery"] == "CONFIRMED"
    assert result["recovery"]["history"][0]["result"] == "START_ACCEPTED"
    target = next(row for row in result["recovery"]["targets"] if row["service"] == "trusted-exporter")
    assert target["attempts_in_window"] == 1
    assert target["cooldown_remaining_seconds"] == 240
    assert result["read_only"] is True
    assert result["trade_execution"] is result["promotion_allowed"] is False
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()} == before


def test_missing_root_does_not_create_any_files(tmp_path: Path) -> None:
    missing = tmp_path / "absent"
    result = runtime_operations(missing, now=NOW)
    assert result["health"]["freshness"] == result["recovery"]["freshness"] == "NOT_CONFIGURED"
    assert result["health"]["summary"]["healthy"] is None
    assert not missing.exists()


def test_stale_future_stopped_and_partial_state_never_claim_current_health(root: Path) -> None:
    health = health_state()
    directory = source(root, "runtime-health", health)
    for age in (181, -1):
        health["checked_at"] = (NOW - timedelta(seconds=age)).isoformat()
        write(directory / "incidents.json", health)
        result = runtime_operations(root, now=NOW)["health"]
        assert result["freshness"] == "STALE"
        assert result["summary"]["healthy"] is None
    health["checked_at"] = NOW.isoformat()
    del health["services"]["spot-auto"]
    write(directory / "incidents.json", health)
    assert runtime_operations(root, now=NOW)["health"]["summary"]["healthy"] is None
    (directory / "run").unlink()
    assert runtime_operations(root, now=NOW)["health"]["freshness"] == "STOPPED_REQUESTED"


def test_unknown_fields_and_history_are_bounded_and_sanitized(root: Path) -> None:
    health = health_state()
    health["secret"] = SECRET
    health["services"]["spot-auto"]["observed"] = SECRET
    health["services"][SECRET] = {"observed": SECRET}
    health["history"] = [{
        "service": "spot-auto", "kind": "INCIDENT", "at": NOW.isoformat(),
        "id": i, "reason": SECRET, "delivery": SECRET, "raw": SECRET,
    } for i in range(30)]
    source(root, "runtime-health", health)
    recovery = recovery_state()
    recovery["targets"]["health-monitor"]["attempts"] = [(NOW + timedelta(seconds=1)).isoformat()]
    source(root, "runtime-recovery", recovery)
    result = runtime_operations(root, now=NOW)
    assert SECRET not in json.dumps(result)
    assert len(result["health"]["history"]) == 20
    assert result["health"]["history"][0]["id"] == 10
    target = next(row for row in result["recovery"]["targets"] if row["service"] == "health-monitor")
    assert target["clock_or_budget_uncertain"] is True
    assert target["attempts_in_window"] is None
    assert target["cooldown_remaining_seconds"] is None


@pytest.mark.parametrize("failure", ["symlink", "hardlink", "world-readable", "oversized", "invalid-json"])
def test_invalid_state_isolated_without_exposing_content(root: Path, failure: str) -> None:
    directory = source(root, "runtime-health", health_state())
    source(root, "runtime-recovery", recovery_state())
    path = directory / "incidents.json"
    if failure in ("symlink", "hardlink"):
        canary = root / "canary"
        write(canary, {"secret": SECRET})
        path.unlink()
        if failure == "symlink":
            path.symlink_to(canary)
        else:
            path.hardlink_to(canary)
    elif failure == "world-readable":
        path.chmod(0o644)
    elif failure == "oversized":
        path.write_text(SECRET * 20000)
    else:
        path.write_text(SECRET)
    result = runtime_operations(root, now=NOW)
    assert result["health"]["freshness"] == "UNAVAILABLE"
    assert result["recovery"]["freshness"] == "FRESH"
    assert SECRET not in json.dumps(result)


class Reader:
    def registry(self) -> dict[str, Any]:
        return {}

    def state(self) -> dict[str, Any]:
        return {}


def test_router_get_only_and_no_cache(root: Path) -> None:
    app = FastAPI()
    app.include_router(build_hermes3d_router(
        Reader(), runtime_operations_reader=lambda: runtime_operations(root, now=NOW),
    ))
    client = TestClient(app)
    response = client.get("/runtime-operations")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["read_only"] is True
    assert client.post("/runtime-operations").status_code == 405
    assert client.get("/state").status_code == 200
    assert not list(root.iterdir())


def test_dashboard_uses_existing_drawer_and_get_only_proxy() -> None:
    panel = (OVERLAY / "features/trading/RuntimeOperationsPanel.tsx").read_text()
    parent = (OVERLAY / "features/trading/ResearchOperationsPanel.tsx").read_text()
    proxy = (OVERLAY / "app/api/trading-runtime/route.ts").read_text()
    assert 'resource=runtime-operations' in panel
    assert 'method: "GET"' in panel
    assert "AbortController" in panel
    assert "Runtime Operations Center" in panel and "ศูนย์ปฏิบัติการระบบ" in panel
    assert '<RuntimeOperationsPanel locale={locale} />' in parent
    assert '"runtime-operations"' in proxy
    assert 'export async function POST' not in proxy
    assert 'method: "POST"' not in panel
    assert "START_ACCEPTED is not proof of readiness" in panel
