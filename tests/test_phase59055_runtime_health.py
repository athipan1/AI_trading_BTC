from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.monitoring import runtime_health as health
from app.monitoring import runtime_health_service as service

NOW = datetime(2026, 12, 4, tzinfo=UTC)
SECRET = "never-forward-this-test-secret"


class Notifier:
    def __init__(self, *, fail: bool = False) -> None:
        self.messages: list[str] = []
        self.fail = fail

    def send_text(self, text: str) -> dict[str, bool]:
        self.messages.append(text)
        if self.fail:
            raise RuntimeError(SECRET)
        return {"sent": True}


def observations(value: str = health.HEALTHY) -> dict[str, str]:
    return {**dict.fromkeys(health.SERVICES, health.HEALTHY), "spot-auto": value}


def test_incident_and_recovery_deduplicated_across_restart(tmp_path: Path) -> None:
    notifier = Notifier()
    service.tick(tmp_path, observations("STOPPED"), notifier, now=NOW)
    assert notifier.messages == []
    for offset in range(1, 250):
        service.tick(tmp_path, observations("STOPPED"), notifier, now=NOW + timedelta(seconds=offset * 30))
    assert len(notifier.messages) == 1
    assert "Incident #1" in notifier.messages[0]
    service.tick(tmp_path, observations(), notifier, now=NOW + timedelta(seconds=7500))
    assert len(notifier.messages) == 1
    state = service.tick(tmp_path, observations(), notifier, now=NOW + timedelta(seconds=7530))
    assert len(notifier.messages) == 2
    assert "RECOVERED" in notifier.messages[1]
    assert state["history"][1]["duration_seconds"] == 7500
    assert all(event["delivery"] == "CONFIRMED" for event in state["history"])
    assert state["services"]["spot-auto"]["incident"] is None
    assert service.read_state(tmp_path) == state


def test_ambiguous_delivery_never_replayed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    notifier = Notifier(fail=True)
    for offset in range(4):
        service.tick(tmp_path, observations("STOPPED"), notifier, now=NOW + timedelta(seconds=offset))
    assert len(notifier.messages) == 1
    state = service.read_state(tmp_path)
    assert state["history"][0]["delivery"] == "UNCONFIRMED"
    assert SECRET not in caplog.text
    assert SECRET not in (tmp_path / service.STATE).read_text()
    state["history"][0]["delivery"] = "ATTEMPTING"
    service.save_state(tmp_path, state)
    recovered_notifier = Notifier()
    state = service.tick(
        tmp_path, observations("STOPPED"), recovered_notifier, now=NOW + timedelta(seconds=5),
    )
    assert not recovered_notifier.messages
    assert state["history"][0]["delivery"] == "UNCONFIRMED"


def test_missing_notifier_does_not_claim_delivery(tmp_path: Path) -> None:
    service.tick(tmp_path, observations("STOPPED"), None, now=NOW)
    state = service.tick(tmp_path, observations("STOPPED"), None, now=NOW + timedelta(seconds=30))
    assert state["history"][0]["delivery"] == "NOT_CONFIGURED"


def test_debounce_reason_change_and_disabled() -> None:
    state: dict = {}
    assert health.advance(state, observations("STOPPED"), now=NOW) == []
    assert health.advance(state, observations(), now=NOW) == []
    assert health.advance(state, observations("STOPPED"), now=NOW) == []
    assert len(health.advance(state, observations("UNKNOWN"), now=NOW)) == 1
    assert health.advance(state, observations("STOPPED"), now=NOW) == []
    assert health.advance(state, observations(health.DISABLED), now=NOW) == []
    assert state["history"][-1]["kind"] == "DISABLED"


def test_log_checks_are_bounded_and_ignore_raw_errors(tmp_path: Path) -> None:
    path = tmp_path / "spot.log"
    strategies = ("baseline", "triple_ema")

    def write(events: list[dict]) -> None:
        path.write_text("\n".join(json.dumps(event) for event in events) + "\n")

    rows = [
        {"strategy_id": "baseline", "event": "NO_TRADE"},
        {"strategy_id": "triple_ema", "event": "WAIT_NEXT_CANDLE"},
        {"event": "FILL_RECONCILIATION", "error_count": 0},
    ]
    write(rows)
    assert health.trading_log_health(path, strategies) == health.HEALTHY
    write(rows + [{"strategy_id": "triple_ema", "event": "CHECK_ERROR", "error": SECRET}])
    assert health.trading_log_health(path, strategies) == "ENGINE_ATTENTION"
    write(rows + [{"event": "FILL_RECONCILIATION", "error_count": 1}])
    assert health.trading_log_health(path, strategies) == "ENGINE_ATTENTION"
    write(rows[:1])
    assert health.trading_log_health(path, strategies) == "LOG_INCOMPLETE"
    os.utime(path, (1, 1))
    assert health.trading_log_health(path, strategies) == "LOG_STALE"


def test_pid_identity_rejects_reused_pid(tmp_path: Path) -> None:
    (tmp_path / "spot-auto.pid").write_text(str(os.getpid()))
    result = health.process_health(tmp_path, "spot-auto", "scripts/not_this_process.py")
    assert result == "PID_IDENTITY_MISMATCH"


def test_private_state_rejects_symlink(tmp_path: Path) -> None:
    canary = tmp_path / "canary"
    canary.write_text(SECRET)
    (tmp_path / service.STATE).symlink_to(canary)
    with pytest.raises(OSError):
        service.tick(tmp_path, observations(), None, now=NOW)
    assert canary.read_text() == SECRET


def test_disabled_does_not_launch_and_stopped_monitor_status(tmp_path: Path) -> None:
    assert service.start(tmp_path)
    assert service.status(tmp_path)["monitor"] == "STOPPED"
    service.mark(tmp_path, "enabled")
    service.mark(tmp_path, "run")
    assert service.status(tmp_path)["monitor"] == "FAILED"
    assert service.stop(tmp_path, timeout=0)


def test_health_shell_does_not_restart_trading_and_scrubs_environment(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[1]
    fake = tmp_path / "python"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import os,sys\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "assert 'PYTHONPATH' not in os.environ\n"
        "print(*sys.argv[1:], sep='\\n')\n"
    )
    fake.chmod(0o700)
    result = subprocess.run(
        ["bash", str(repo / "scripts/btc-stack.sh"), "health-status"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET, "PYTHONPATH": SECRET},
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert result.stdout.splitlines() == ["-m", service.MODULE, "status"]
    assert SECRET not in result.stdout + result.stderr



def test_child_lease_and_secret_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service.mark(tmp_path, "enabled")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", SECRET)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", SECRET)
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("PYTHONPATH", SECRET)
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "OFF")
    monkeypatch.delenv("BTC_HERMES_ALERT_CHANNEL_ID", raising=False)
    real_popen = subprocess.Popen
    children = []

    def spawn(args: list[str], **kwargs: object) -> subprocess.Popen:
        assert SECRET not in str(kwargs["env"])
        assert "LD_PRELOAD" not in kwargs["env"]
        child = real_popen(
            [sys.executable, "-c",
             "import os,sys,time; from pathlib import Path; os.fstat(int(sys.argv[1])); "
             "exec('while Path(sys.argv[2]).exists(): time.sleep(0.02)')",
             args[-1], str(tmp_path / "run")],
            **kwargs,
        )
        children.append(child)
        return child

    monkeypatch.setattr(service.subprocess, "Popen", spawn)
    try:
        assert service.start(tmp_path)
        assert service.start(tmp_path)
        assert len(children) == 1
        assert service.stop(tmp_path, timeout=5)
        assert children[0].wait(timeout=5) == 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
