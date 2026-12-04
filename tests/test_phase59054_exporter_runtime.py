from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.integrations.hermes_agent import runtime as rt
from app.integrations.hermes_agent.runtime_lock import lock_busy, private_fd, try_lock

REPO = Path(__file__).resolve().parents[1]
SECRET = "FAKE_SECRET_MUST_NOT_APPEAR"


def test_disabled_exporter_does_not_spawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("disabled exporter must not spawn")

    monkeypatch.setattr(rt.subprocess, "Popen", forbidden)
    assert rt.start(tmp_path)
    assert rt.status(tmp_path)["exporter_health"] == "DISABLED"
    assert not rt.marker(tmp_path, "run")


def test_startup_error_is_sanitized_and_recoverable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    rt.mark(tmp_path, "enabled")

    def fail(*args: object, **kwargs: object) -> None:
        raise PermissionError(errno.EACCES, SECRET)

    monkeypatch.setattr(rt.subprocess, "Popen", fail)
    with pytest.raises(PermissionError):
        rt.start(tmp_path)
    status = rt.status(tmp_path)
    assert status["exporter"] == "STOPPED"
    assert status["exporter_health"] == "FAILED"
    assert status["run_requested"] is True
    assert SECRET not in caplog.text
    assert "errno=13" in caplog.text
    assert not lock_busy(tmp_path / rt.LEASE)
    assert rt.stop(tmp_path, timeout=0)


def test_real_child_holds_single_lease_and_scrubbed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt.mark(tmp_path, "enabled")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", SECRET)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", SECRET)
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("PYTHONPATH", SECRET)
    monkeypatch.setenv("LD_LIBRARY_PATH", SECRET)
    real_popen = subprocess.Popen
    children = []
    # Exercise inherited lifetime lock without making network requests.
    code = (
        "import os,sys,time\n"
        "from pathlib import Path\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "assert 'DISCORD_BOT_TOKEN' not in os.environ\n"
        "assert 'OPENROUTER_API_KEY' not in os.environ\n"
        "assert 'PYTHONPATH' not in os.environ\n"
        "assert 'LD_PRELOAD' not in os.environ\n"
        "assert 'LD_LIBRARY_PATH' not in os.environ\n"
        "os.fstat(int(sys.argv[1]))\n"
        "while Path(sys.argv[2]).exists(): time.sleep(0.02)\n"
    )

    def spawn(args: list[str], **kwargs: object) -> subprocess.Popen:
        assert args[1:5] == ["-m", rt.MODULE, "watch", "--lease-fd"]
        assert SECRET not in str(kwargs["env"])
        child = real_popen(
            [sys.executable, "-c", code, args[-1], str(tmp_path / "run")], **kwargs,
        )
        children.append(child)
        return child

    monkeypatch.setattr(rt.subprocess, "Popen", spawn)
    try:
        assert rt.start(tmp_path)
        assert rt.start(tmp_path)
        assert len(children) == 1
        assert rt.status(tmp_path)["exporter"] == "RUNNING"
        assert rt.status(tmp_path)["exporter_health"] == "STARTING"
        assert rt.stop(tmp_path, timeout=5)
        assert children[0].wait(timeout=5) == 0
        assert rt.status(tmp_path)["exporter_health"] == "STOPPED"
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


def test_refresh_backoff_caps_and_recovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt.mark(tmp_path, "enabled")
    rt.mark(tmp_path, "run")
    delays = []
    calls = []

    def export(path: Path) -> None:
        assert path == tmp_path / "research.json"
        calls.append(1)
        if len(calls) <= 6:
            raise ValueError(SECRET)

    def wait(root: Path, seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == 7:
            (root / "run").unlink()

    monkeypatch.setattr(rt, "export_snapshot", export)
    monkeypatch.setattr(rt, "_wait", wait)
    rt.watch(tmp_path)
    assert delays == [5, 10, 20, 40, 60, 60, 300]
    assert rt.last_state(tmp_path) == "STOPPED"


def test_failed_refresh_keeps_existing_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt.mark(tmp_path, "enabled")
    rt.mark(tmp_path, "run")
    snapshot = tmp_path / "research.json"
    snapshot.write_bytes(b"previous snapshot")

    def fail(path: Path) -> None:
        raise OSError("unavailable")

    def wait(root: Path, seconds: float) -> None:
        assert rt.last_state(root) == "DEGRADED"
        assert snapshot.read_bytes() == b"previous snapshot"
        (root / "run").unlink()

    monkeypatch.setattr(rt, "export_snapshot", fail)
    monkeypatch.setattr(rt, "_wait", wait)
    rt.watch(tmp_path)


def test_stop_timeout_prevents_duplicate_start(tmp_path: Path) -> None:
    rt.mark(tmp_path, "enabled")
    rt.mark(tmp_path, "run")
    fd = private_fd(tmp_path / rt.LEASE)
    try:
        assert try_lock(fd)
        assert not rt.stop(tmp_path, timeout=0)
        assert rt.status(tmp_path)["exporter_health"] == "STOPPING"
        assert not rt.start(tmp_path)
    finally:
        os.close(fd)
    assert rt.stop(tmp_path, timeout=0)


def test_unexpected_worker_exit_reported_failed(tmp_path: Path) -> None:
    rt.mark(tmp_path, "enabled")
    rt.mark(tmp_path, "run")
    rt.report(tmp_path, "HEALTHY")
    assert rt.status(tmp_path)["exporter_health"] == "FAILED"


def test_status_never_claims_stale_snapshot_healthy(tmp_path: Path) -> None:
    rt.mark(tmp_path, "enabled")
    rt.mark(tmp_path, "run")
    rt.report(tmp_path, "HEALTHY")
    with rt.service_lock(tmp_path):
        assert rt.status(tmp_path)["snapshot"] == "MISSING"
        assert rt.status(tmp_path)["exporter_health"] == "DEGRADED"


def test_unsafe_exporter_files_refused(tmp_path: Path) -> None:
    canary = tmp_path / ".env"
    canary.write_text(SECRET, encoding="utf-8")
    (tmp_path / rt.LEASE).symlink_to(canary)
    with pytest.raises(OSError):
        rt.status(tmp_path)
    assert canary.read_text(encoding="utf-8") == SECRET


@pytest.mark.parametrize("command", ["start", "stop", "restart", "status"])
def test_shell_exporter_dispatch_uses_clean_environment(tmp_path: Path, command: str) -> None:
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import os,sys\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "assert 'PYTHONPATH' not in os.environ\n"
        "print(*sys.argv[1:], sep='\\n')\n",
        encoding="utf-8",
    )
    python.chmod(0o700)
    result = subprocess.run(
        ["bash", str(REPO / "scripts/btc-stack.sh"), f"exporter-{command}"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET, "PYTHONPATH": SECRET},
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert result.stdout.splitlines() == ["-m", rt.MODULE, command]
    assert SECRET not in result.stdout + result.stderr


def test_termux_actual_exporter_parent_loader(tmp_path: Path) -> None:
    prefix = "/data/data/com.termux/files/usr"
    preload = os.environ.get("LD_PRELOAD", "")
    if os.environ.get("PREFIX") != prefix or preload not in {
        f"{prefix}/lib/libtermux-exec.so", f"{prefix}/lib/libtermux-exec-ld-preload.so",
    } or not Path(preload).is_file():
        pytest.skip("requires native Termux with known exec loader")
    python = tmp_path / "python"
    python.write_text(
        f"#!{sys.executable}\n"
        "import os,sys,subprocess\n"
        f"assert os.environ.get('LD_PRELOAD') == {preload!r}\n"
        "assert 'BINANCE_TESTNET_API_SECRET' not in os.environ\n"
        "from tempfile import TemporaryFile\n"
        "with TemporaryFile() as f:\n"
        "    env = {k: v for k, v in os.environ.items() if k != 'LD_PRELOAD'}\n"
        "    subprocess.run([sys.executable, '-c', 'pass'], env=env,\n"
        "                   pass_fds=(f.fileno(),), start_new_session=True, check=True)\n"
        "print('EXPORTER_PARENT_EXEC_PASS')\n",
        encoding="utf-8",
    )
    python.chmod(0o700)
    result = subprocess.run(
        ["bash", str(REPO / "scripts/btc-stack.sh"), "exporter-status"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
             "BTC_STACK_BACKEND": "termux", "BINANCE_TESTNET_API_SECRET": SECRET},
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert result.stdout.strip() == "EXPORTER_PARENT_EXEC_PASS"
