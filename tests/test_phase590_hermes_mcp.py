from __future__ import annotations

import asyncio
import sys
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

def test_stdio_round_trip(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def check() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m", "app.integrations.hermes_agent.mcp_server",
                "--snapshot", str(tmp_path / "missing.json"),
            ],
        )
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            listing = await session.list_tools()
            assert [tool.name for tool in listing.tools] == ["get_research_status"]
            response = await session.call_tool("get_research_status", {})
            assert not response.isError
            assert "MISSING" in str(response.content)
            rejected = await session.call_tool("place_order", {})
            assert rejected.isError

    asyncio.run(asyncio.wait_for(check(), timeout=30))
