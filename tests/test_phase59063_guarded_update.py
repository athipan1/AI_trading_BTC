from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.auto_trading import guarded_update, runtime_adoption
from app.auto_trading.maintenance import POSITION_FILES, ROOT, MaintenanceGate
from app.integrations.hermes3d.runtime_operations import MAINTENANCE_COUNT_KEYS


def flat_exchange() -> dict[str, Any]:
    return {**dict.fromkeys(MAINTENANCE_COUNT_KEYS, 0), "spot_btc_inventory": False}


def test_even_flat_adopted_idle_observations_do_not_authorize_restart() -> None:
    result = guarded_update.build_report(
        mode="DRAIN", exchange=flat_exchange(), local={"local_state_clear": True},
        orphaned_clear=True, adoption=dict.fromkeys(runtime_adoption.ENGINES, "DRAIN_OBSERVED"),
        research="IDLE_OBSERVED",
    )
    assert result["runtime_adoption_verified"] is True
    assert result["exchange_verified"] is True
    assert result["restart_authorized"] is result["research_job_verified"] is False
    assert result["readiness"] == "BLOCKED"
    assert result["blockers"] == ["RESEARCH_QUIESCENCE_UNVERIFIED", "LIFECYCLE_HANDOFF_REQUIRED"]


def test_live_position_unknown_api_and_old_engines_block() -> None:
    exchange = flat_exchange()
    exchange.update(futures_positions=1, futures_algo_orders=None, spot_btc_inventory=True)
    result = guarded_update.build_report(
        mode="DRAIN", exchange=exchange, local={"local_state_clear": False},
        orphaned_clear=False, adoption={}, research="ACTIVE_CHILD",
    )
    assert not result["exchange_verified"] and not result["runtime_adoption_verified"]
    assert {
        "RUNTIME_ADOPTION_UNVERIFIED", "EXCHANGE_UNVERIFIED", "EXCHANGE_EXPOSURE_OR_ORDERS",
        "SPOT_INVENTORY_REVIEW_REQUIRED", "LOCAL_STATE_NOT_CLEAR",
        "ORPHANED_OR_UNREADABLE_POSITIONS", "RESEARCH_ACTIVITY_OR_UNVERIFIED",
    } <= set(result["blockers"])
    assert result["restart_authorized"] is False


def test_orphaned_position_is_not_flat(tmp_path: Path) -> None:
    for name in POSITION_FILES:
        (tmp_path / name).write_text("[]")
    assert guarded_update.orphan_free(tmp_path)
    (tmp_path / POSITION_FILES[0]).write_text('[{"status":"ORPHANED"}]')
    assert not guarded_update.orphan_free(tmp_path)
    (tmp_path / POSITION_FILES[0]).unlink()
    assert not guarded_update.orphan_free(tmp_path)


def test_adoption_uses_actual_pid_mode_inode_and_freshness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    runtime_adoption.publish_adoption("spot-auto", gate)
    path = gate.directory / "spot-auto-adoption.json"
    payload = json.loads(path.read_text())
    assert path.stat().st_mode & 0o777 == 0o600
    assert payload["pid"] == os.getpid()
    monkeypatch.setattr(runtime_adoption, "native_identity", lambda *args: (payload["pid"], payload["start"]))

    def status(now: datetime | None = None) -> str:
        return runtime_adoption.adoption_status(
            tmp_path, gate.directory, Path("/proc"), "spot-auto", now=now or datetime.now(UTC),
        )

    assert status() == "DRAIN_OBSERVED"
    assert status(datetime.now(UTC) + timedelta(seconds=181)) == "UNVERIFIED"
    assert status(datetime.now(UTC) - timedelta(seconds=1)) == "UNVERIFIED"
    gate.resume()
    assert status() == "UNVERIFIED"
    gate.enable()
    assert status() == "UNVERIFIED"  # same mode, different generation
    runtime_adoption.publish_adoption("spot-auto", gate)
    assert status() == "DRAIN_OBSERVED"
    monkeypatch.setattr(runtime_adoption, "native_identity", lambda *args: (payload["pid"], "999999999"))
    assert status() == "UNVERIFIED"


def test_adoption_write_failure_does_not_interrupt_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise PermissionError("private failure")

    monkeypatch.setattr(runtime_adoption.tempfile, "mkstemp", fail)
    runtime_adoption.publish_adoption("spot-auto", gate)
    assert gate.status() == "DRAIN"


def test_no_adoption_from_missing_or_world_readable_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    monkeypatch.setattr(runtime_adoption, "native_identity", lambda *args: (123, "42"))

    def status() -> str:
        return runtime_adoption.adoption_status(
            tmp_path, gate.directory, Path("/proc"), "spot-auto", now=datetime.now(UTC),
        )

    assert status() == "UNVERIFIED"
    path = gate.directory / "spot-auto-adoption.json"
    path.write_text("{}")
    path.chmod(0o644)
    assert status() == "UNVERIFIED"


def test_research_lock_and_child_observations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guarded_update, "native_identity", lambda *args: (123, "42"))
    proc = tmp_path / "proc"
    children = proc / "123/task/123/children"
    children.parent.mkdir(parents=True)
    children.write_text("")
    lock = tmp_path / "research" / ".phase562_daily.lock"
    lock.parent.mkdir()

    def status(path: Path | None = lock) -> str:
        return guarded_update.research_observation(tmp_path, proc, path)

    assert status(None) == "UNVERIFIED"
    assert status() == "IDLE_OBSERVED"
    lock.mkdir()
    assert status() == "ACTIVE_OR_STALE_LOCK"
    lock.rmdir()
    children.write_text("456 ")
    assert status() == "ACTIVE_CHILD"
    children.unlink()
    assert status() == "UNVERIFIED"


def test_native_restart_refuses_even_if_preflight_exits_zero(tmp_path: Path) -> None:
    script = tmp_path / "scripts/btc-stack.sh"
    script.parent.mkdir()
    script.write_text((ROOT / "scripts/btc-stack.sh").read_text())
    (tmp_path / ".env").write_text("")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    python = fake_bin / "python"
    shell = shutil.which("sh")
    assert shell is not None
    python.write_text(f"#!{shell}\nprintf 'PREFLIGHT_ONLY\\n'\nexit 0\n")
    python.chmod(0o700)
    env = {
        **os.environ, "BTC_STACK_BACKEND": "termux",
        "PHASE562_CONFIG": str(tmp_path / "missing.env"),
        "PATH": str(fake_bin) + ":" + os.environ["PATH"],
    }
    result = subprocess.run(["bash", str(script), "restart"], env=env, capture_output=True, text=True)
    assert result.returncode == 1
    assert "PREFLIGHT_ONLY" in result.stdout
    assert "Full native restart blocked" in result.stderr
    assert not (tmp_path / "runtime").exists()


def test_no_mutating_lifecycle_calls_in_guarded_dispatch() -> None:
    script = (ROOT / "scripts/btc-stack.sh").read_text()
    assert "termux:restart) termux_guarded_restart ;;" in script
    assert "termux:maintenance-preflight) termux_maintenance_preflight ;;" in script
    assert "termux:restart) termux_stop" not in script


def test_research_diagnostics_distinguish_missing_children_and_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(guarded_update, "native_identity", lambda *args: (123, "42"))
    proc = tmp_path / "proc"
    lock = tmp_path / ".phase562_daily.lock"

    def diagnose() -> dict[str, str]:
        return guarded_update.research_diagnostics(tmp_path, proc, lock)

    assert guarded_update.research_diagnostics(
        tmp_path, proc, None, config_issue="CONFIG_SCOPE_MISMATCH",
    ) == {"status": "UNVERIFIED", "reason": "CONFIG_SCOPE_MISMATCH"}
    assert diagnose()["reason"] == "PROC_CHILDREN_UNAVAILABLE"
    lock.mkdir()
    assert diagnose() == {"status": "ACTIVE_OR_STALE_LOCK", "reason": "RUNNER_LOCK_PRESENT"}
    lock.rmdir()
    children = proc / "123/task/123/children"
    children.parent.mkdir(parents=True)
    children.write_text("not-a-pid")
    assert diagnose()["reason"] == "PROC_CHILDREN_INVALID"
    children.write_text("456 ")
    assert diagnose() == {"status": "ACTIVE_CHILD", "reason": "SCHEDULER_CHILD_PRESENT"}
    children.write_text("")
    assert diagnose() == {"status": "IDLE_OBSERVED", "reason": "NO_CHILD_OR_LOCK_OBSERVED"}
    lock.symlink_to(children)
    assert diagnose()["reason"] == "LOCK_TYPE_INVALID"


def test_inspection_never_calls_exchange_or_changes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(guarded_update, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["guarded_update", "inspect", "--config-issue", "CONFIG_MISSING"])

    def forbidden() -> None:
        pytest.fail("inspection must never call exchange probes")

    monkeypatch.setattr(guarded_update, "configured_brokers", forbidden)
    assert guarded_update.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["readiness"] == "BLOCKED"
    assert result["restart_authorized"] is False
    assert result["research_diagnostics"]["reason"] == "CONFIG_MISSING"
    assert not list(tmp_path.iterdir())


def test_inspect_dispatch_reports_missing_config_without_leaking_values(tmp_path: Path) -> None:
    script = tmp_path / "scripts/btc-stack.sh"
    script.parent.mkdir()
    script.write_text((ROOT / "scripts/btc-stack.sh").read_text())
    (tmp_path / ".env").write_text("")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    python = fake_bin / "python"
    shell = shutil.which("sh")
    assert shell is not None
    python.write_text(f'#!{shell}\nprintf "%s\\n" "$@"\nexit 1\n')
    python.chmod(0o700)
    env = {
        **os.environ, "BTC_STACK_BACKEND": "termux",
        "PHASE562_CONFIG": str(tmp_path / "missing.env"),
        "PATH": str(fake_bin) + ":" + os.environ["PATH"],
    }
    result = subprocess.run(
        ["bash", str(script), "maintenance-inspect"], env=env, capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        "-m", "app.auto_trading.guarded_update", "inspect", "--config-issue", "CONFIG_MISSING",
    ]
    assert not (tmp_path / "runtime").exists()
