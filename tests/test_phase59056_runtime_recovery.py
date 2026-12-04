from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.integrations.hermes_agent.runtime_lock import private_fd, try_lock
from app.monitoring import runtime_health_service as health
from app.monitoring import runtime_recovery as recovery

NOW = datetime(2026, 12, 5, tzinfo=UTC)
SECRET = "not-a-real-token"


class Notifier:
    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_text(self, text: str) -> dict[str, bool]:
        self.messages.append(text)
        return {"sent": True}


@pytest.fixture
def roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    root = tmp_path / "runtime-recovery"
    root.mkdir(mode=0o700)
    monitor = tmp_path / "runtime-health"
    monitor.mkdir(mode=0o700)
    monkeypatch.setattr(health, "monitor_root", lambda: monitor)
    health.mark(root, "enabled")
    health.mark(root, "run")
    return root, monitor


def check(root: Path, seconds: int, notifier: Notifier | None = None) -> dict:
    return recovery.tick(root, notifier, now=NOW + timedelta(seconds=seconds))


def test_only_allowlisted_requested_dead_targets_recovered(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, monitor = roots
    calls = []

    def start(name: str, path: Path) -> bool:
        calls.append((name, path))
        return True

    monkeypatch.setattr(recovery, "_start_target", start)
    health.mark(root.parent, "enabled")
    health.mark(root.parent, "run")
    health.mark(monitor, "enabled")
    health.mark(monitor, "run")
    check(root, 0)
    assert not calls
    state = check(root, 30)
    assert calls == [("trusted-exporter", root.parent), ("health-monitor", monitor)]
    assert all(event["result"] == "START_ACCEPTED" for event in state["history"])
    assert set(state["targets"]) == set(recovery.TARGETS)
    with pytest.raises(ValueError):
        recovery.target("spot-auto", root.parent)
    with pytest.raises(ValueError):
        recovery.target("restricted-client", root.parent)


def test_intentional_stop_and_live_lease_never_restart(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, monitor = roots
    health.mark(root.parent, "enabled")
    health.mark(monitor, "enabled")
    health.mark(monitor, "run")
    fd = private_fd(monitor / health.LEASE)
    try:
        assert try_lock(fd)

        def forbidden(*args: object) -> bool:
            raise AssertionError("must not start")

        monkeypatch.setattr(recovery, "_start_target", forbidden)
        for offset in (0, 30, 60):
            state = check(root, offset)
        assert state["targets"]["trusted-exporter"]["observed"] == "NOT_REQUESTED"
        assert state["targets"]["health-monitor"]["observed"] == "LEASE_ACTIVE"
        assert state.get("history", []) == []
    finally:
        os.close(fd)


def test_cooldown_and_persistent_budget_escalate_once(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = roots
    health.mark(root.parent, "enabled")
    health.mark(root.parent, "run")
    calls = []
    notifier = Notifier()

    def fail(name: str, path: Path) -> bool:
        calls.append(name)
        return False

    monkeypatch.setattr(recovery, "_start_target", fail)
    for offset in (0, 30, 60, 90, 329, 330, 360, 630, 660, 930, 960, 4000):
        state = check(root, offset, notifier)
    assert calls == ["trusted-exporter"] * 3
    assert state["targets"]["trusted-exporter"]["latched"] is True
    assert len(notifier.messages) == 1
    assert [e["kind"] for e in state["history"]] == ["START_ATTEMPT"] * 3 + ["ESCALATION"]
    assert state["history"][-1]["result"] == "CONFIRMED"
    with pytest.raises(RuntimeError):
        recovery.reset(root)
    assert recovery.stop(root, timeout=0)
    recovery.reset(root)
    state = health.read_state(root)
    assert not state["targets"]["trusted-exporter"]["latched"]
    assert state["targets"]["trusted-exporter"]["attempts"] == []
    assert len(state["history"]) == 6


def test_control_lock_and_recheck_intent(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = roots
    health.mark(root.parent, "enabled")
    health.mark(root.parent, "run")
    calls = []
    monkeypatch.setattr(recovery, "_start_target", lambda *args: calls.append(args))
    fd = private_fd(root.parent / recovery.exporter.CONTROL)
    try:
        assert try_lock(fd)
        check(root, 0)
        check(root, 30)
        assert not calls
        (root.parent / "run").unlink()
    finally:
        os.close(fd)
    check(root, 60)
    assert not calls


def test_interrupted_attempt_is_not_replayed_and_backward_clock_blocks(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = roots
    health.mark(root.parent, "enabled")
    health.mark(root.parent, "run")
    state = {
        "targets": {"trusted-exporter": {"bad": 2, "attempts": [
            (NOW + timedelta(seconds=100)).isoformat(),
        ], "latched": False}},
        "history": [{"kind": "START_ATTEMPT", "result": "ATTEMPTING"}],
    }
    health.save_state(root, state)
    calls = []
    monkeypatch.setattr(recovery, "_start_target", lambda *args: calls.append(args))
    state = check(root, 30)
    assert not calls
    assert state["history"][0]["result"] == "UNCONFIRMED"
    assert state["targets"]["trusted-exporter"]["observed"] == "CLOCK_UNCERTAIN"


def test_attempt_is_persisted_before_start(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = roots
    health.mark(root.parent, "enabled")
    health.mark(root.parent, "run")

    def start(name: str, path: Path) -> bool:
        state = health.read_state(root)
        assert state["history"][-1]["result"] == "ATTEMPTING"
        assert len(state["targets"][name]["attempts"]) == 1
        return True

    monkeypatch.setattr(recovery, "_start_target", start)
    check(root, 0)
    assert check(root, 30)["history"][-1]["result"] == "START_ACCEPTED"


def test_worker_environment_never_inherits_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("BINANCE_TESTNET_API_SECRET", "OPENROUTER_API_KEY", "DISCORD_BOT_TOKEN",
                "LD_LIBRARY_PATH", "PYTHONPATH", "LD_PRELOAD"):
        monkeypatch.setenv(key, SECRET)
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "HERMES_DISCORD")
    env = recovery.worker_environment()
    assert SECRET not in env.values()
    assert env["BTC_NOTIFICATION_CHANNEL"] == "HERMES_DISCORD"
    assert "LD_PRELOAD" not in env


def test_shell_status_does_not_start_trading(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    fake = tmp_path / "python"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import os,sys\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "print(*sys.argv[1:], sep='\\n')\n"
    )
    fake.chmod(0o700)
    result = subprocess.run(
        ["bash", str(repo / "scripts/btc-stack.sh"), "recovery-status"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET},
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert result.stdout.splitlines() == ["-m", recovery.MODULE, "status"]
    assert SECRET not in result.stdout + result.stderr



def test_watchdog_single_worker_lease(
    roots: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, _ = roots
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "OFF")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", SECRET)
    monkeypatch.delenv("BTC_HERMES_ALERT_CHANNEL_ID", raising=False)
    real_popen = subprocess.Popen
    children = []

    def spawn(args: list[str], **kwargs: object) -> subprocess.Popen:
        assert SECRET not in str(kwargs["env"])
        child = real_popen(
            [sys.executable, "-c",
             "import os,sys,time; from pathlib import Path; os.fstat(int(sys.argv[1])); "
             "exec('while Path(sys.argv[2]).exists(): time.sleep(0.02)')",
             args[-1], str(root / "run")],
            **kwargs,
        )
        children.append(child)
        return child

    monkeypatch.setattr(recovery.subprocess, "Popen", spawn)
    try:
        assert recovery.start(root)
        assert recovery.start(root)
        assert len(children) == 1
        assert recovery.stop(root, timeout=5)
        assert children[0].wait(timeout=5) == 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
