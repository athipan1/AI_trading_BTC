from __future__ import annotations

import asyncio
from pathlib import Path

import pytest


def test_mcp_exposes_only_read_tool(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from app.integrations.hermes_agent.mcp_server import build_server

    async def check() -> None:
        server = build_server(tmp_path / "missing.json")
        tools = await server.list_tools()
        assert [tool.name for tool in tools] == ["get_research_status"]
        assert tools[0].annotations.readOnlyHint is True
        assert not tools[0].inputSchema.get("properties")
        assert not await server.list_resources()
        assert not await server.list_prompts()

    asyncio.run(check())
