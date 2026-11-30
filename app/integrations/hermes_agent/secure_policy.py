"""Phase 5.9.0.1: narrow, typed capabilities; no general command or file API."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path

from app.integrations.hermes_agent.snapshot import MAX_AGE_SECONDS, project

ACTION = "RECORD_RESEARCH_OBSERVATION"
TOOLS = ("get_research_status", "get_research_memory", "propose_memory_capture")
HEX = re.compile(r"[0-9a-f]{64}")
MEMORY_SCHEMA = "hermes_approved_memory_v1"


def private_root() -> Path:
    root = Path.home() / ".local/state/btc-hermes"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    meta = root.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise PermissionError("operator directory must be private and owned by current UID")
    return root


def observation(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("invalid observation")
    stamp = datetime.fromisoformat(str(value["captured_at"]))
    if stamp.tzinfo is None:
        raise ValueError("timestamp requires timezone")
    return {"captured_at": stamp.astimezone(UTC).isoformat(), "data": project(value.get("data"))}


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def fresh(value: dict[str, object], now: datetime) -> bool:
    age = (now - datetime.fromisoformat(str(value["captured_at"]))).total_seconds()
    return 0 <= age <= MAX_AGE_SECONDS


def validate_digest(value: str) -> str:
    if HEX.fullmatch(value) is None:
        raise ValueError("invalid observation digest")
    return value


def clean_environment(source: dict[str, str]) -> dict[str, str]:
    """Trusted exporter subprocess needs no exchange, LLM or Discord secrets."""
    allowed = ("HOME", "PATH", "PREFIX", "TMPDIR", "LANG", "LC_ALL", "ANDROID_ROOT", "ANDROID_DATA")
    return {key: source[key] for key in allowed if key in source}
