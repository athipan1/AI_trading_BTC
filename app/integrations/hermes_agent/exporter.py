"""Operator-side one-shot export from the existing loopback research API."""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from app.integrations.hermes_agent.snapshot import MAX_BYTES, envelope

LOGGER = logging.getLogger(__name__)


def fetch_operations(port: int) -> object:
    # No URL input, proxies, redirects, request body, authentication, or arbitrary routes.
    if not 1 <= port <= 65535:
        raise ValueError("invalid port")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/research/operations", headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("research API unavailable")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("oversized research response")
        return json.loads(raw)
    finally:
        connection.close()


def export_snapshot(path: Path, *, port: int = 8000) -> None:
    payload = envelope(fetch_operations(port), now=datetime.now(UTC))
    # Parent must already exist and be controlled by the operator, never the Agent.
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".hermes-agent-", delete=False,
        ) as stream:
            temp_path = Path(stream.name)
            json.dump(payload, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        export_snapshot(args.output, port=args.port)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        LOGGER.error("Hermes snapshot export failed; previous snapshot will expire")
        return 1
    LOGGER.info("Hermes read-only snapshot exported")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
