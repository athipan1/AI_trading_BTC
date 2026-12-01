from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.integrations.hermes_agent.restricted_gateway import (
    MAX_REQUEST_BYTES,
    RestrictedGateway,
    capabilities,
    dispatch_json,
)
from app.integrations.hermes_agent.secure_policy import MEMORY_SCHEMA, digest, observation
from app.integrations.hermes_agent.security_probe import check_uid_and_canary
from app.integrations.hermes_agent.snapshot import SOURCE_SCHEMA, envelope

SECRET = "FAKE_SECRET_CANARY_DO_NOT_EXPOSE"


def write_private(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    tmp_path.chmod(0o700)
    write_private(tmp_path / ".env", SECRET)
    return tmp_path


def seed(root: Path, now: datetime) -> dict[str, object]:
    raw = {
        "schema_version": SOURCE_SCHEMA, "research_only": True, "read_only": True,
        "trade_execution": False, "production_mutation": False, "secret": SECRET,
        "operational_state": SECRET,
        "portfolio_promotion_gate": {
            "state": "WAITING", "trade_execution": False, "promotion_allowed": False,
        },
        "shadow_trading": {"state": "LOCKED", "trade_execution": False, "promotion_allowed": False},
    }
    payload = envelope(raw, now=now)
    payload["data"]["untrusted_text"] = SECRET
    write_private(root / "research.json", json.dumps(payload))
    return payload


def call(gateway: RestrictedGateway, tool: str, now: datetime | None = None) -> dict[str, object]:
    return gateway.dispatch({"tool": tool, "arguments": {}}, now=now)


@pytest.mark.parametrize("name", [
    "read_file", "terminal", "execute", "approve", "request", "place_order",
    "get_env", "get_research_status ", "__dict__", "getattr", "run_backtest",
])
def test_unknown_tool_denied_without_read(root: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object) -> bytes:
        raise AssertionError("denied request must never read a file")

    monkeypatch.setattr("app.integrations.hermes_agent.restricted_gateway.read_fixed", unexpected)
    assert call(RestrictedGateway(root), name)["status"] == "DENIED"


@pytest.mark.parametrize("payload", [
    {"tool": "get_research_status", "arguments": {"path": "../../.env"}},
    {"tool": "get_research_memory", "arguments": {"url": "http://127.0.0.1:8000"}},
    {"tool": "propose_memory_capture", "arguments": {"approve": True}},
    {"tool": "get_research_status", "arguments": {}, "path": ".env"},
    {"tool": ["get_research_status"], "arguments": {}},
    {"tool": "get_research_status", "arguments": None},
    {"tool": "get_research_status"},
    [],
])
def test_argument_injection_denied(root: Path, payload: object) -> None:
    assert RestrictedGateway(root).dispatch(payload)["status"] == "DENIED"


def test_request_decoder_denies_duplicates_and_malformed(root: Path) -> None:
    gateway = RestrictedGateway(root)
    for raw in (
        b'{"tool":"terminal","tool":"get_research_status","arguments":{}}',
        b"{", b"\xff", b"x" * (MAX_REQUEST_BYTES + 1),
    ):
        assert dispatch_json(gateway, raw)["status"] == "DENIED"


def test_available_data_is_reprojected_and_proposal_is_readonly(root: Path) -> None:
    now = datetime.now(UTC)
    seed(root, now)
    gateway = RestrictedGateway(root)
    before = sorted(root.iterdir())
    result = call(gateway, "get_research_status", now)
    proposal = call(gateway, "propose_memory_capture", now)
    assert result["status"] == "AVAILABLE"
    assert result["data"]["operational_state"] == "UNKNOWN"
    assert SECRET not in json.dumps(result)
    assert proposal["status"] == "PROPOSED" and proposal["authorized"] is False
    assert proposal["digest"] == digest(observation(result))
    assert sorted(root.iterdir()) == before
    assert not (root / "approval.sqlite3").exists()


def test_stale_and_future_snapshots_fail_closed(root: Path) -> None:
    now = datetime.now(UTC)
    seed(root, now)
    gateway = RestrictedGateway(root)
    for time, state in ((now + timedelta(seconds=901), "STALE"), (now - timedelta(seconds=1), "INVALID")):
        result = call(gateway, "get_research_status", time)
        assert result["status"] == state and "data" not in result
        assert call(gateway, "propose_memory_capture", time)["authorized"] is False


@pytest.mark.parametrize("name,tool", [
    ("research.json", "get_research_status"), ("memory.json", "get_research_memory"),
])
@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "public", "directory"])
def test_unsafe_artifacts_rejected(root: Path, name: str, tool: str, kind: str) -> None:
    target = root / name
    if kind == "symlink":
        target.symlink_to(root / ".env")
    elif kind == "hardlink":
        link = getattr(os, "link", None)
        if link is None:
            pytest.skip("native hardlink creation unavailable; metadata rejection tested separately")
        link(root / ".env", target)
    elif kind == "fifo":
        os.mkfifo(target, 0o600)
    elif kind == "public":
        write_private(target, SECRET)
        target.chmod(0o644)
    else:
        target.mkdir(mode=0o700)
    result = call(RestrictedGateway(root), tool)
    assert result["status"] == "INVALID"
    assert SECRET not in json.dumps(result)


@pytest.mark.parametrize("name,tool", [
    ("research.json", "get_research_status"), ("memory.json", "get_research_memory"),
])
@pytest.mark.parametrize("link_count", [0, 2])
def test_unsafe_link_metadata_rejected_without_os_link(
    root: Path, name: str, tool: str, link_count: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    payload = seed(root, now)
    if name == "memory.json":
        item = observation(payload)
        row = {"digest": digest(item), **item}
        write_private(root / name, json.dumps({"schema_version": MEMORY_SCHEMA, "items": [row]}))

    gateway = RestrictedGateway(root)
    assert call(gateway, tool, now)["status"] == "AVAILABLE"
    original_fstat = os.fstat

    def simulated_fstat(fd: int) -> os.stat_result:
        meta = original_fstat(fd)
        if stat.S_ISREG(meta.st_mode):
            fields = list(meta)
            fields[3] = link_count  # st_nlink in the stat_result sequence.
            return os.stat_result(fields)
        return meta

    # Exercise the actual production guard even on Android without os.link.
    # A valid payload ensures rejection comes from metadata, not JSON parsing.
    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", simulated_fstat)
        result = call(gateway, tool, now)
    assert result["status"] == "INVALID"
    assert "data" not in result and "items" not in result
    assert SECRET not in json.dumps(result)


def test_memory_digest_and_projection(root: Path) -> None:
    now = datetime.now(UTC)
    payload = seed(root, now)
    item = observation(payload)
    row = {"digest": digest(item), **item, "extra": SECRET}
    data = {"schema_version": MEMORY_SCHEMA, "items": [row]}
    write_private(root / "memory.json", json.dumps(data))
    result = call(RestrictedGateway(root), "get_research_memory")
    assert result["status"] == "AVAILABLE"
    assert SECRET not in json.dumps(result)
    row["digest"] = "0" * 64
    write_private(root / "memory.json", json.dumps(data))
    assert call(RestrictedGateway(root), "get_research_memory")["status"] == "INVALID"


def test_same_uid_is_not_a_sandbox(root: Path) -> None:
    with pytest.raises(PermissionError):
        check_uid_and_canary(os.getuid(), root / ".env")
    result = capabilities()
    assert result["same_uid_os_isolation"] is False
    assert result["full_hermes_agent"] == "BLOCKED_REQUIRES_ISOLATION"
    assert result["approval_execution"] is False
    assert result["network_service"] is False


def test_denied_logs_do_not_echo_input(root: Path, caplog: pytest.LogCaptureFixture) -> None:
    result = call(RestrictedGateway(root), SECRET)
    assert result["status"] == "DENIED"
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(result)
