from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.integrations.hermes_agent import client_runtime as rt
from app.integrations.hermes_agent.restricted_config import CONFIG_NAME
from app.integrations.hermes_agent.restricted_transport import RemoteError
from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock

REPO = Path(__file__).resolve().parents[1]
SECRET = "FAKE_TRADING_SECRET_NEVER_IN_CHILD"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    tmp_path.chmod(0o700)
    config = tmp_path / CONFIG_NAME
    config.write_text(json.dumps({
        "guild_id": "123456789012345678", "channel_id": "223456789012345678",
        "user_id": "323456789012345678", "model": "test/model:free",
        "openrouter_key": "sk-or-v1-fake-test-credential",
        "discord_token": "fake.discord.bot-token-credential",
    }), encoding="utf-8")
    config.chmod(0o600)
    return tmp_path


def test_disabled_default_does_not_spawn(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("disabled service must not spawn")

    monkeypatch.setattr(rt.subprocess, "Popen", forbidden)
    assert rt.start(root)
    assert rt.status(root)["restricted_client"] == "DISABLED"
    assert not (root / rt.RUN).exists()


def test_manual_client_not_adopted_or_killed(root: Path) -> None:
    rt.mark(root, rt.ENABLED)
    fd = private_fd(root / rt.CLIENT_LOCK)
    try:
        assert try_lock(fd)
        assert rt.status(root)["restricted_client"] == "MANUAL_RUNNING"
        assert not rt.start(root)
        assert not rt.stop(root, timeout=0)
        assert lock_busy(root / rt.CLIENT_LOCK)
    finally:
        os.close(fd)


def test_real_child_inherits_lease_clean_env_and_cooperative_stop(
    root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Spawn a real offline test child, not Discord or OpenRouter. Exercise the
    # actual descriptor inheritance, duplicate suppression and marker stop.
    rt.mark(root, rt.ENABLED)
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", SECRET)
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("PYTHONPATH", SECRET)
    real_popen = subprocess.Popen
    children: list[subprocess.Popen] = []
    seen: list[dict] = []

    def spawn(args: list[str], **kwargs: object) -> subprocess.Popen:
        seen.append(kwargs)
        assert args[:4] == [sys.executable, "-m", rt.MODULE, "watch"]
        assert "--allow-configured-paid" not in args
        env = kwargs["env"]
        assert SECRET not in json.dumps(env)
        assert "LD_PRELOAD" not in env and "LD_LIBRARY_PATH" not in env
        fd = kwargs["pass_fds"][0]
        child = real_popen([
            sys.executable, "-c",
            "import os,sys,time; from pathlib import Path; "
            "os.fstat(int(sys.argv[1])); "
            "p=Path(sys.argv[2]); "
            "exec('while p.exists(): time.sleep(0.05)')",
            str(fd), str(root / rt.RUN),
        ], **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(rt.subprocess, "Popen", spawn)
    try:
        with rt.control(root):
            assert rt.start(root)
        assert rt.status(root)["supervisor_active"] is True
        with rt.control(root):
            assert rt.start(root)
        assert len(seen) == 1
        with rt.control(root):
            assert rt.stop(root, timeout=5)
        assert children[0].wait(timeout=5) == 0
        assert rt.status(root)["restricted_client"] == "STOPPED"
        assert (root / rt.ENABLED).exists()
    finally:
        (root / rt.RUN).unlink(missing_ok=True)
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


def test_supervisor_transient_startup_retry_then_ready(
    root: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt.mark(root, rt.ENABLED)
    rt.mark(root, rt.RUN)
    monkeypatch.setattr(rt, "STARTUP_BACKOFF", 0)
    calls: list[bool] = []

    def fake_poll(path: Path, cfg: object, **kwargs: object) -> None:
        calls.append(kwargs["allow_paid"])
        if len(calls) == 1:
            raise RemoteError(503)
        kwargs["on_health"]("RUNNING")
        fd = private_fd(path / rt.CLIENT_LOCK)
        try:
            assert try_lock(fd)
            assert rt.status(path)["restricted_client"] == "RUNNING"
            kwargs["on_health"]("DEGRADED")
            assert rt.status(path)["restricted_client"] == "DEGRADED"
            (path / rt.RUN).unlink()
            assert kwargs["should_stop"]()
        finally:
            os.close(fd)

    monkeypatch.setattr(rt, "poll", fake_poll)
    fd = private_fd(root / rt.LEASE)
    try:
        assert try_lock(fd)
        assert rt.watch(root, fd) == 0
        assert calls == [False, False]
        assert rt.last_state(root) == "STOPPED"
    finally:
        os.close(fd)


@pytest.mark.parametrize("code,ready,expected", [
    (401, False, 1), (403, False, 1), (404, True, 1), (503, False, 3),
])
def test_fatal_or_bounded_retries(
    root: Path, monkeypatch: pytest.MonkeyPatch, code: int, ready: bool, expected: int,
) -> None:
    rt.mark(root, rt.ENABLED)
    rt.mark(root, rt.RUN)
    monkeypatch.setattr(rt, "STARTUP_BACKOFF", 0)
    calls = []

    def fail(*args: object, **kwargs: object) -> None:
        calls.append(1)
        if ready:
            kwargs["on_health"]("RUNNING")
        raise RemoteError(code)

    monkeypatch.setattr(rt, "poll", fail)
    fd = private_fd(root / rt.LEASE)
    try:
        assert try_lock(fd)
        assert rt.watch(root, fd) == 1
        assert len(calls) == expected
    finally:
        os.close(fd)
    assert rt.status(root)["restricted_client"] == "FAILED"


def test_stop_timeout_and_stale_lease(root: Path) -> None:
    rt.mark(root, rt.ENABLED)
    rt.mark(root, rt.RUN)
    fd = private_fd(root / rt.LEASE)
    try:
        assert try_lock(fd)
        assert not rt.stop(root, timeout=0)
        assert rt.status(root)["restricted_client"] == "STOPPING"
        assert not rt.start(root)
    finally:
        os.close(fd)
    assert rt.stop(root, timeout=0)


def test_unsafe_runtime_files_and_control_lock(root: Path) -> None:
    canary = root / ".env"
    canary.write_text(SECRET, encoding="utf-8")
    (root / rt.CLIENT_LOCK).symlink_to(canary)
    with pytest.raises(OSError):
        rt.status(root)
    assert canary.read_text(encoding="utf-8") == SECRET
    (root / rt.CLIENT_LOCK).unlink()
    with rt.control(root), pytest.raises(BlockingIOError), rt.control(root):
        pass
    fd = private_fd(root / rt.LOG)
    os.close(fd)
    (root / rt.LOG).chmod(0o644)
    with pytest.raises(PermissionError):
        private_fd(root / rt.LOG)


def test_shell_dispatch_scrubs_inherited_environment(tmp_path: Path) -> None:
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        "assert not os.environ.get('BINANCE_TESTNET_API_SECRET')\n"
        "assert not os.environ.get('PYTHONPATH')\n"
        "print(*sys.argv[1:], sep='\\n')\n",
        encoding="utf-8",
    )
    python.chmod(0o700)
    result = subprocess.run(
        ["bash", str(REPO / "scripts/btc-stack.sh"), "ai-status"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET, "PYTHONPATH": SECRET},
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.splitlines() == ["-m", rt.MODULE, "status"]
    assert SECRET not in result.stdout + result.stderr


def test_stack_wiring_order_and_aliases() -> None:
    script = (REPO / "scripts/btc-stack.sh").read_text(encoding="utf-8")
    installer = (REPO / "scripts/install_btc_commands.sh").read_text(encoding="utf-8")
    start = script.split("termux_start_impl() {", 1)[1].split("\n}", 1)[0]
    stop = script.split("termux_stop() {", 1)[1].split("\n}", 1)[0]
    assert start.index("termux_agent_exporter start") < start.index("termux_restricted_optional start")
    assert stop.index("termux_restricted_optional stop") < stop.index("termux_agent_exporter stop")
    assert "termux_restricted_optional status" in script
    for command in ("enable", "disable", "start", "stop", "restart", "status"):
        assert f"btc-ai-{command}" in script and f"btc-ai-{command}" in installer



def test_invalid_config_fails_without_spawn(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt.mark(root, rt.ENABLED)
    (root / CONFIG_NAME).chmod(0o644)

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("invalid configuration must not spawn")

    monkeypatch.setattr(rt.subprocess, "Popen", forbidden)
    with pytest.raises(PermissionError):
        rt.start(root)
    assert rt.status(root)["restricted_client"] == "FAILED"
    assert not lock_busy(root / rt.LEASE)



@pytest.mark.parametrize("prefix,preload,accepted", [
    ("/data/data/com.termux/files/usr", "libtermux-exec.so", True),
    ("/data/data/com.termux/files/usr", "libtermux-exec-ld-preload.so", True),
    ("/data/data/com.termux/files/usr", "libevil.so", False),
    ("/tmp/other", "libtermux-exec.so", False),
    ("/data/data/com.termux/files/usr", "libtermux-exec.so:/tmp/evil.so", False),
    ("/data/data/com.termux/files/usr", "libtermux-exec.so /tmp/evil.so", False),
    ("/data/data/com.termux/files/usr", "../lib/libtermux-exec.so", False),
    ("/data/data/com.termux/files/usr", "", False),
])
def test_termux_parent_loader_exact_allowlist(prefix: str, preload: str, accepted: bool) -> None:
    script = (REPO / "scripts/btc-stack.sh").read_text(encoding="utf-8")
    helper = "termux_ai_loader() {" + script.split("termux_ai_loader() {", 1)[1].split("\n}", 1)[0] + "\n}"
    value = f"{prefix}/lib/{preload}" if preload else ""
    result = subprocess.run(
        ["bash", "-c", helper + '\ntermux_ai_loader "$1" "$2"', "probe", prefix, value],
        capture_output=True, text=True, check=True,
    )
    assert result.stdout == (value if accepted else "")


def test_termux_parent_loader_actual_dispatch(tmp_path: Path) -> None:
    prefix = "/data/data/com.termux/files/usr"
    preload = os.environ.get("LD_PRELOAD", "")
    if os.environ.get("PREFIX") != prefix or preload not in {
        f"{prefix}/lib/libtermux-exec.so", f"{prefix}/lib/libtermux-exec-ld-preload.so",
    } or not Path(preload).is_file():
        pytest.skip("requires native Termux with known exec loader")
    # Exercise the actual shell entry point and parent environment, with no
    # network, no real credentials, and no managed runtime state changes.
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, subprocess\n"
        f"assert os.environ.get('LD_PRELOAD') == {preload!r}\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "assert 'PYTHONPATH' not in os.environ\n"
        "from tempfile import TemporaryFile\n"
        "with TemporaryFile() as f:\n"
        "    env = {k: v for k, v in os.environ.items() if k != 'LD_PRELOAD'}\n"
        "    subprocess.run([sys.executable, '-c', 'pass'], env=env,\n"
        "                   pass_fds=(f.fileno(),), start_new_session=True, check=True)\n"
        "print('PARENT_EXEC_PASS')\n",
        encoding="utf-8",
    )
    python.chmod(0o700)
    result = subprocess.run(
        ["bash", str(REPO / "scripts/btc-stack.sh"), "ai-status"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET, "PYTHONPATH": SECRET},
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert result.stdout.strip() == "PARENT_EXEC_PASS"



def test_child_environment_never_inherits_loader_or_secrets() -> None:
    # Do not modify the actual loader of the native Termux test parent.
    source = {
        "HOME": "/home/operator", "PREFIX": "/data/data/com.termux/files/usr",
        "LD_PRELOAD": "/data/data/com.termux/files/usr/lib/libtermux-exec.so",
        "LD_LIBRARY_PATH": SECRET, "BINANCE_TESTNET_API_SECRET": SECRET,
        "DISCORD_BOT_TOKEN": SECRET, "OPENROUTER_API_KEY": SECRET,
    }
    assert rt.clean_environment(source) == {"HOME": source["HOME"], "PREFIX": source["PREFIX"]}
