"""Same-UID research boundary for a trusted, fixed-function client, NOT a Hermes sandbox.

Never give untrusted model code, plugins or shell access to this process or its UID.
Only structured requests cross the boundary. No network server or Agent launcher.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import stat
import sys
from datetime import datetime
from pathlib import Path

from app.integrations.hermes_agent.secure_mcp import decode_memory, propose_result
from app.integrations.hermes_agent.secure_policy import MEMORY_SCHEMA, TOOLS, private_root
from app.integrations.hermes_agent.snapshot import MAX_BYTES, decode_snapshot, snapshot_unavailable

LOGGER = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 2048
MODE = "RESTRICTED_RESEARCH_ONLY"
FULL_AGENT_STATUS = "BLOCKED_REQUIRES_ISOLATION"


def denied() -> dict[str, object]:
    return {"status": "DENIED", "authorized": False, "trade_execution": False}


def _private(meta: os.stat_result) -> bool:
    return meta.st_uid == os.getuid() and not meta.st_mode & 0o077


def read_fixed(root: Path, name: str) -> bytes:
    """Open only fixed private regular files without following a symlink or blocking on a FIFO."""
    if name not in ("research.json", "memory.json"):
        raise PermissionError("unknown artifact")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        if not _private(os.fstat(directory)):
            raise PermissionError("invalid artifact directory")
        fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=directory)
        try:
            meta = os.fstat(fd)
            if (
                not stat.S_ISREG(meta.st_mode)
                or not _private(meta)
                or meta.st_nlink != 1
                or meta.st_size > MAX_BYTES
            ):
                raise PermissionError("invalid artifact")
            # Duplicate the validated descriptor; never reopen a path.
            with os.fdopen(os.dup(fd), "rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("oversized artifact")
            return data
        finally:
            os.close(fd)
    finally:
        os.close(directory)


class RestrictedGateway:
    """Operator constructs once with its private root; callers cannot supply a path."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def _snapshot(self, now: datetime | None) -> dict[str, object]:
        try:
            return decode_snapshot(read_fixed(self._root, "research.json"), now=now)
        except FileNotFoundError:
            return snapshot_unavailable("MISSING")
        except (OSError, ValueError, AttributeError, NotImplementedError):
            return snapshot_unavailable("INVALID")

    def _memory(self) -> dict[str, object]:
        try:
            return decode_memory(read_fixed(self._root, "memory.json"))
        except FileNotFoundError:
            status = "MISSING"
        except (OSError, ValueError, AttributeError, NotImplementedError):
            status = "INVALID"
        return {"schema_version": MEMORY_SCHEMA, "advisory_only": True, "status": status}

    def dispatch(self, request: object, *, now: datetime | None = None) -> dict[str, object]:
        # No name normalization, parameter forwarding, reflection, shell, URLs or paths.
        if (
            type(request) is not dict
            or set(request) != {"tool", "arguments"}
            or type(request["tool"]) is not str
            or request["tool"] not in TOOLS
            or type(request["arguments"]) is not dict
            or request["arguments"]
        ):
            LOGGER.warning("Restricted gateway denied request")
            return denied()
        tool = request["tool"]
        if tool == "get_research_status":
            return self._snapshot(now)
        if tool == "get_research_memory":
            return self._memory()
        if tool == "propose_memory_capture":
            return propose_result(self._snapshot(now))
        return denied()


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def dispatch_json(gateway: RestrictedGateway, raw: bytes) -> dict[str, object]:
    if len(raw) > MAX_REQUEST_BYTES:
        LOGGER.warning("Restricted gateway denied oversized request")
        return denied()
    try:
        request = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        LOGGER.warning("Restricted gateway denied malformed request")
        return denied()
    return gateway.dispatch(request)


def capabilities() -> dict[str, object]:
    return {
        "mode": MODE,
        "same_uid_os_isolation": False,
        "full_hermes_agent": FULL_AGENT_STATUS,
        "allowed_tools": list(TOOLS),
        "arbitrary_code_execution": False,
        "trade_execution": False,
        "approval_execution": False,
        "network_service": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capabilities", "request"))
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "capabilities":
        result = capabilities()
    else:
        try:
            gateway = RestrictedGateway(private_root())
            result = dispatch_json(gateway, sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1))
        except (OSError, ValueError):
            result = denied()
    print(json.dumps(result, ensure_ascii=True))
    return 1 if result.get("status") == "DENIED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
