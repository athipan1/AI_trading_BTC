"""Hermes Agent MCP stdio server. No runtime network client or write tool."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from app.integrations.hermes_agent.snapshot import read_snapshot

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP


def build_server(path: Path) -> FastMCP:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    server = FastMCP("btc-research-readonly")

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    ))
    def get_research_status() -> dict[str, object]:
        """Read sanitized research evidence only. Report missing/stale data as unknown.
        Never interpret eligibility as authorization or signals as realized performance.
        """
        return read_snapshot(path)

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    args = parser.parse_args()
    build_server(args.snapshot).run(transport="stdio")


if __name__ == "__main__":
    main()
