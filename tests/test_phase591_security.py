from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.integrations.hermes_agent.approval import ApprovalLedger
from app.integrations.hermes_agent.secure_mcp import propose, read_memory
from app.integrations.hermes_agent.secure_policy import TOOLS, clean_environment, digest, observation
from app.integrations.hermes_agent.security_probe import check_uid_and_canary
from app.integrations.hermes_agent.snapshot import SOURCE_SCHEMA, envelope, read_snapshot


def snapshot(path: Path, now: datetime) -> str:
    raw = {
        "schema_version": SOURCE_SCHEMA, "research_only": True, "read_only": True,
        "trade_execution": False, "production_mutation": False, "api_key": "not-exported",
        "portfolio_promotion_gate": {
            "state": "WAITING", "trade_execution": False, "promotion_allowed": False,
        },
        "shadow_trading": {"state": "LOCKED", "trade_execution": False, "promotion_allowed": False},
    }
    path.write_text(json.dumps(envelope(raw, now=now)), encoding="utf-8")
    return digest(observation(read_snapshot(path, now=now)))


def test_approval_is_exact_single_use(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    path = tmp_path / "research.json"
    pin = snapshot(path, now)
    ledger = ApprovalLedger(tmp_path / "approval.sqlite3")
    assert propose(path)["authorized"] is False
    with pytest.raises(ValueError):
        ledger.request(path, "0" * 64, now=now)
    req = ledger.request(path, pin, now=now)
    assert not ledger.memory()["items"]
    assert ledger.decide(req["id"], approve=True, now=now) == "APPROVED"
    with pytest.raises(PermissionError):
        ledger.decide(req["id"], approve=True, now=now)
    with pytest.raises(ValueError):
        ledger.request(path, pin, now=now)
    target = tmp_path / "memory.json"
    target.write_text(json.dumps(ledger.memory()), encoding="utf-8")
    report = read_memory(target)
    assert report["status"] == "AVAILABLE"
    assert "not-exported" not in json.dumps(report)
    assert len(report["items"]) == 1


def test_expiry_denial_and_clock_rollback(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    path = tmp_path / "research.json"
    pin = snapshot(path, now)
    ledger = ApprovalLedger(tmp_path / "approval.sqlite3")
    for decision, time, expected in (
        (True, now + timedelta(seconds=300), "EXPIRED"),
        (True, now - timedelta(seconds=1), "EXPIRED"),
        (False, now, "DENIED"),
    ):
        req = ledger.request(path, pin, now=now)
        assert ledger.decide(req["id"], approve=decision, now=time) == expected
    assert not ledger.memory()["items"]


def test_secret_environment_not_inherited() -> None:
    assert clean_environment({"HOME": "/tmp", "BINANCE_KEY": "secret",
                              "OPENROUTER_API_KEY": "secret", "DISCORD_BOT_TOKEN": "secret"}) == {"HOME": "/tmp"}


def test_same_uid_refused(tmp_path: Path) -> None:
    import os

    with pytest.raises(PermissionError):
        check_uid_and_canary(os.getuid(), tmp_path / "missing")


def test_secure_tools_exactly_allowlisted(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from app.integrations.hermes_agent.secure_mcp import build_server

    async def check() -> None:
        server = build_server(tmp_path / "snapshot", tmp_path / "memory")
        tools = await server.list_tools()
        assert {tool.name for tool in tools} == set(TOOLS)
        assert all(not tool.inputSchema.get("properties") for tool in tools)
        assert not await server.list_resources()
        assert not await server.list_prompts()

    asyncio.run(check())
