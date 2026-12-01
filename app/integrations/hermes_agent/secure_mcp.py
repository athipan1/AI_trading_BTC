"""Phase 5.9.0.1–5.9.1 isolated MCP: read and propose, never approve or execute."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from app.integrations.hermes_agent.secure_policy import ACTION, MEMORY_SCHEMA, digest, observation
from app.integrations.hermes_agent.snapshot import MAX_BYTES, read_snapshot

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP


def decode_memory(raw: bytes) -> dict[str, object]:
    base: dict[str, object] = {"schema_version": MEMORY_SCHEMA, "advisory_only": True}
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError("oversized memory")
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("schema_version") != MEMORY_SCHEMA:
            raise ValueError("invalid memory schema")
        rows = payload["items"]
        if not isinstance(rows, list) or len(rows) > 50:
            raise ValueError("invalid memory size")
        items = []
        for row in rows:
            item = observation(row)
            if digest(item) != row.get("digest"):
                raise ValueError("memory digest mismatch")
            items.append({"digest": digest(item), **item})
        return {**base, "status": "AVAILABLE", "items": items}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return {**base, "status": "INVALID"}


def read_memory(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return {"schema_version": MEMORY_SCHEMA, "advisory_only": True, "status": "MISSING"}
    except OSError:
        return {"schema_version": MEMORY_SCHEMA, "advisory_only": True, "status": "INVALID"}
    return decode_memory(raw)


def propose_result(result: dict[str, object]) -> dict[str, object]:
    if result["status"] != "AVAILABLE":
        return {"status": result["status"], "authorized": False}
    return {"status": "PROPOSED", "action": ACTION, "digest": digest(observation(result)),
            "authorized": False, "operator_confirmation_required": True}


def propose(path: Path) -> dict[str, object]:
    return propose_result(read_snapshot(path))


def build_server(snapshot: Path, memory: Path) -> FastMCP:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    server = FastMCP("btc-secure-research")
    annotations = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
    )

    @server.tool(annotations=annotations)
    def get_research_status() -> dict[str, object]:
        """Read current sanitized research status. Never infer trading performance."""
        return read_snapshot(snapshot)

    @server.tool(annotations=annotations)
    def get_research_memory() -> dict[str, object]:
        """Read historical operator-approved observations, not training labels or live evidence."""
        return read_memory(memory)

    @server.tool(annotations=annotations)
    def propose_memory_capture() -> dict[str, object]:
        """Propose a fixed observation digest for manual operator review; no state change."""
        return propose(snapshot)

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--memory", type=Path, required=True)
    args = parser.parse_args()
    build_server(args.snapshot, args.memory).run(transport="stdio")


if __name__ == "__main__":
    main()
