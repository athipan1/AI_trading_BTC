"""Read-only Termux runtime health probes and durable incident transitions."""
from __future__ import annotations

import http.client
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.auto_trading.maintenance import MaintenanceGate
from app.integrations.hermes_agent import client_runtime, runtime
from app.research.ownership import owner_report, policy

PROCESSES = {
    "spot-auto": "scripts/run_binance_testnet_auto.py",
    "futures-short": "scripts/run_binance_futures_testnet_short.py",
    "spot-monitor": "scripts/monitor_binance_testnet_positions.py",
    "hermes3d-sidecar": "scripts/run_hermes3d_sidecar.py",
    "trading-runtime": "app.api.main:app",
    "phase562-scheduler": "scripts/run_phase562_termux_scheduler.py",
}
SERVICES = (*PROCESSES, "runtime-api", "hermes3d-office", "trusted-exporter", "restricted-client")
HEALTHY = "HEALTHY"
DISABLED = "DISABLED"
CHECKS_REQUIRED = 2
HISTORY_LIMIT = 200
STALE_LOG_SECONDS = 300


def process_health(pid_dir: Path, name: str, expected: str) -> str:
    try:
        with (pid_dir / f"{name}.pid").open("rb") as stream:
            raw = stream.read(32)
        pid = int(raw)
        if pid <= 1:
            return "INVALID_PID"
        os.kill(pid, 0)
        with Path(f"/proc/{pid}/cmdline").open("rb") as stream:
            args = stream.read(8192).split(b"\0")
        if not any(arg == expected.encode() or arg.endswith(b"/" + expected.encode()) for arg in args):
            return "PID_IDENTITY_MISMATCH"
        return HEALTHY
    except (FileNotFoundError, ProcessLookupError):
        return "STOPPED"
    except (OSError, ValueError):
        return "UNKNOWN"


def trading_log_health(path: Path, strategies: tuple[str, ...]) -> str:
    """Bounded read; only fixed event names leave the probe."""
    try:
        age = time.time() - path.stat().st_mtime
        if age > STALE_LOG_SECONDS:
            return "LOG_STALE"
        if age < -5:
            return "UNKNOWN"
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 65536))
            raw = stream.read(65536)
    except OSError:
        return "LOG_UNAVAILABLE"
    latest: dict[str, str] = {}
    for line in raw.splitlines():
        try:
            item = json.loads(line)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if not isinstance(item, dict):
            continue
        event = item.get("event")
        if not isinstance(event, str):
            continue
        strategy = item.get("strategy_id")
        if strategy in ("baseline", "triple_ema", "triple_ema_short"):
            latest[strategy] = event
        if event == "FILL_RECONCILIATION":
            latest["fills"] = "FILL_ERROR" if item.get("error_count", 0) else "OK"
    if any(value in {
        "CHECK_ERROR", "FUTURES_SHORT_CHECK_ERROR", "AUTO_TRADING_HALTED", "SPOT_MARKET_BLOCKED",
        "FUTURES_SHORT_HALTED", "POSITION_RECONCILIATION_REQUIRED", "FILL_ERROR",
    } for value in latest.values()):
        return "ENGINE_ATTENTION"
    if not all(strategy in latest for strategy in strategies) or "fills" not in latest:
        return "LOG_INCOMPLETE"
    return HEALTHY


def http_health(port: int, path: str, *, json_health: bool = False) -> str:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            return "HTTP_UNHEALTHY"
        if json_health:
            payload = json.loads(response.read(4097))
            if not isinstance(payload, dict) or payload.get("status") != "ok":
                return "HTTP_UNHEALTHY"
        return HEALTHY
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return "HTTP_UNAVAILABLE"
    finally:
        connection.close()


def collect(repo: Path, hermes_root: Path) -> dict[str, str]:
    pid_dir = repo / "runtime/pids"
    result = {name: process_health(pid_dir, name, command) for name, command in PROCESSES.items()}
    gate = MaintenanceGate(repo / "state/research-maintenance")
    owner_policy = policy(gate)
    if owner_policy != "LEGACY":
        result["phase562-scheduler"] = (
            HEALTHY if owner_policy == "PROOT_ONLY" and owner_report(gate, repo)["owner_observed"]
            else "UNKNOWN"
        )
    for name in ("spot-auto", "futures-short"):
        if result[name] == HEALTHY:
            strategies = ("baseline", "triple_ema") if name == "spot-auto" else ("triple_ema_short",)
            result[name] = trading_log_health(repo / "runtime/logs" / f"{name}.log", strategies)
    result["runtime-api"] = http_health(8000, "/health", json_health=True)
    result["hermes3d-office"] = http_health(3000, "/office")
    try:
        exporter = runtime.status(hermes_root)
        result["trusted-exporter"] = (
            DISABLED if exporter["enabled"] is False else
            HEALTHY if exporter["exporter_health"] == HEALTHY and exporter["snapshot"] == "AVAILABLE"
            else "EXPORTER_UNHEALTHY"
        )
    except (OSError, ValueError, KeyError):
        result["trusted-exporter"] = "UNKNOWN"
    try:
        client = client_runtime.status(hermes_root)
        result["restricted-client"] = (
            DISABLED if client["restricted_client"] == DISABLED else
            HEALTHY if client["restricted_client"] == "RUNNING" else "CLIENT_UNHEALTHY"
        )
    except (OSError, ValueError, KeyError):
        result["restricted-client"] = "UNKNOWN"
    return result


def advance(
    state: dict[str, Any], observations: dict[str, str], *, now: datetime,
) -> list[dict[str, Any]]:
    """Two consecutive bad/good checks, one incident per service, no periodic spam."""
    services = state.setdefault("services", {})
    history = state.setdefault("history", [])
    events = []
    stamp = now.astimezone(UTC).isoformat()
    for name in SERVICES:
        reason = observations[name]
        row = services.setdefault(name, {"bad": 0, "good": 0, "incident": None})
        row["observed"] = reason
        incident = row["incident"]
        if reason == DISABLED:
            row["bad"] = row["good"] = 0
            if incident is not None:
                event = {
                    "id": incident["id"], "service": name, "kind": "DISABLED",
                    "at": stamp, "delivery": "NOT_APPLICABLE",
                }
                history.append(event)
                row["incident"] = None
            continue
        if reason == HEALTHY:
            row["bad"] = 0
            row["good"] = min(CHECKS_REQUIRED, row["good"] + 1)
            if incident is not None and row["good"] >= CHECKS_REQUIRED:
                opened = datetime.fromisoformat(incident["at"])
                event = {
                    "id": incident["id"], "service": name, "kind": "RECOVERY",
                    "reason": HEALTHY, "at": stamp,
                    "duration_seconds": max(0, int((now - opened).total_seconds())),
                    "delivery": "PENDING",
                }
                events.append(event)
                row["incident"] = None
        else:
            row["good"] = 0
            row["bad"] = min(CHECKS_REQUIRED, row["bad"] + 1)
            if incident is None and row["bad"] >= CHECKS_REQUIRED:
                sequence = state.get("sequence", 0) + 1
                state["sequence"] = sequence
                incident = {"id": sequence, "at": stamp, "reason": reason}
                row["incident"] = incident
                events.append({
                    "id": sequence, "service": name, "kind": "INCIDENT",
                    "reason": reason, "at": stamp, "delivery": "PENDING",
                })
    history.extend(events)
    state["history"] = history[-HISTORY_LIMIT:]
    state["checked_at"] = stamp
    return events


def message(event: dict[str, Any]) -> str:
    label = "RECOVERED" if event["kind"] == "RECOVERY" else "ATTENTION REQUIRED"
    lines = [
        f"AI Trading BTC | Runtime Health | {label}",
        f"Incident #{event['id']} | {event['service']}",
        f"Status: {event['reason']}",
        f"UTC: {event['at']}",
        "Observation only — no trading or promotion authority.",
    ]
    if event["kind"] == "RECOVERY":
        lines.append(f"Observed incident duration: {event['duration_seconds']}s")
    return "\n".join(lines)
