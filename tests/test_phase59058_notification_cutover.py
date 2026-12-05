from pathlib import Path
from unittest.mock import Mock

import pytest

from app.notifications import cutover

CHANNEL = "123456789012345678"
ENV = {"BTC_NOTIFICATION_CHANNEL": "HERMES_DISCORD", "BTC_HERMES_ALERT_CHANNEL_ID": CHANNEL}


def test_explicit_mode_and_channel_required() -> None:
    assert cutover.check_environment(ENV, CHANNEL) == []
    assert "wrong_notification_mode" in cutover.check_environment({}, CHANNEL)
    for mode in ("LINE", "DISCORD", "OFF", "unknown"):
        assert cutover.check_environment({**ENV, "BTC_NOTIFICATION_CHANNEL": mode}, CHANNEL)
    assert cutover.check_environment(ENV, "987654321098765432")


def test_legacy_secrets_only_block_retirement() -> None:
    env = {**ENV, "LINE_CHANNEL_ACCESS_TOKEN": "secret"}
    assert cutover.check_environment(env, CHANNEL) == []
    assert cutover.check_environment(env, CHANNEL, retired=True) == ["legacy_credentials_present"]


def test_process_environment_filters_and_rejects_duplicates() -> None:
    assert cutover.process_environment(
        b"API_SECRET=hidden\0BTC_NOTIFICATION_CHANNEL=HERMES_DISCORD\0"
    ) == {"BTC_NOTIFICATION_CHANNEL": "HERMES_DISCORD"}
    with pytest.raises(ValueError):
        cutover.process_environment(b"BTC_NOTIFICATION_CHANNEL=LINE\0BTC_NOTIFICATION_CHANNEL=OFF\0")


def make_process(root: Path, proc: Path, name: str, script: str) -> Path:
    pid_dir = root / "runtime" / "pids"
    pid_dir.mkdir(parents=True)
    (pid_dir / f"{name}.pid").write_text("123\n")
    directory = proc / "123"
    directory.mkdir(parents=True)
    (directory / "stat").write_bytes(b"123 (python worker) S " + b"0 " * 18 + b"42 0")
    (directory / "cmdline").write_bytes(b"python\0" + script.encode() + b"\0--watch\0")
    (directory / "cwd").symlink_to(root, target_is_directory=True)
    (directory / "environ").write_bytes(
        b"\0".join(f"{key}={value}".encode() for key, value in ENV.items()) + b"\0"
    )
    return directory


def test_process_checks_fail_closed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    proc = tmp_path / "proc"
    name, script = next(iter(cutover.PRODUCERS.items()))
    directory = make_process(root, proc, name, script)

    def check() -> list[str]:
        return cutover.check_process(root, proc, name, script, CHANNEL, retired=True)

    assert check() == []
    (directory / "environ").write_bytes(b"BTC_NOTIFICATION_CHANNEL=LINE\0")
    assert "wrong_notification_mode" in check()
    (directory / "cmdline").write_bytes(b"python\0other.py\0")
    assert check() == ["unexpected_process"]
    (directory / "stat").unlink()
    assert check() == ["process_unverified"]


def test_zombie_is_not_live() -> None:
    with pytest.raises(ValueError):
        cutover.process_start(b"123 (python) Z " + b"0 " * 18 + b"42 0")


def test_cli_blocks_delivery_for_line(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "LINE")
    monkeypatch.setenv("BTC_HERMES_ALERT_CHANNEL_ID", CHANNEL)
    monkeypatch.setattr("sys.argv", ["cutover", "--channel-id", CHANNEL, "--send-test"])
    route = Mock()
    monkeypatch.setattr(cutover, "select_notifier", route)
    assert cutover.main() == 1
    route.assert_not_called()
    assert '"synthetic_delivery": "blocked"' in capsys.readouterr().out


def test_cli_confirmed_only_on_ack(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.argv", ["cutover", "--channel-id", CHANNEL, "--send-test"])
    notifier = Mock()
    notifier.send_text.return_value = {"sent": True, "status_code": 200}
    monkeypatch.setattr(cutover, "select_notifier", Mock(return_value=notifier))
    assert cutover.main() == 0
    assert '"synthetic_delivery": "confirmed"' in capsys.readouterr().out
    notifier.send_text.return_value = {"sent": False}
    assert cutover.main() == 1
    assert '"synthetic_delivery": "unconfirmed"' in capsys.readouterr().out


@pytest.mark.parametrize("loader", [
    b"/system/bin/linker64",
    b"/apex/com.android.runtime/bin/linker64",
    b"/system/bin/linker",
    b"/apex/com.android.runtime/bin/linker",
])
def test_android_linker_process(tmp_path: Path, loader: bytes) -> None:
    root = tmp_path / "repo"
    proc = tmp_path / "proc"
    name, script = next(iter(cutover.PRODUCERS.items()))
    directory = make_process(root, proc, name, script)
    argv = [loader, b"/data/data/com.termux/files/usr/bin/python3.12", script.encode(), b""]
    (directory / "cmdline").write_bytes(b"\0".join(argv))
    assert cutover.check_process(root, proc, name, script, CHANNEL, retired=True) == []
    (directory / "environ").write_bytes(b"BTC_NOTIFICATION_CHANNEL=LINE\0")
    assert cutover.check_process(root, proc, name, script, CHANNEL, retired=False) == [
        "wrong_notification_mode", "alert_channel_mismatch",
    ]


@pytest.mark.parametrize("prefix", [
    [b"bash", b"python"],
    [b"/tmp/linker64", b"/data/data/com.termux/files/usr/bin/python"],
    [b"/system/bin/linker64", b"/tmp/python"],
    [b"/system/bin/linker64", b"/data/data/com.termux/files/usr/bin/bash"],
    [b"bash"],
    [b"python", b"-c"],
])
def test_reject_unrecognized_process_prefix(tmp_path: Path, prefix: list[bytes]) -> None:
    script = "scripts/run_binance_testnet_auto.py"
    assert not cutover.matches_process([*prefix, script.encode()], tmp_path, script)


def test_exact_script_path_required(tmp_path: Path) -> None:
    script = "scripts/run_binance_testnet_auto.py"
    assert cutover.matches_process([b"python3.12", str(tmp_path / script).encode()], tmp_path, script)
    assert not cutover.matches_process([b"python", b"/tmp/" + script.encode()], tmp_path, script)


@pytest.mark.parametrize("name,script", list(cutover.PRODUCERS.items()))
def test_observed_termux_process(tmp_path: Path, name: str, script: str) -> None:
    root = tmp_path / "repo"
    proc = tmp_path / "proc"
    directory = make_process(root, proc, name, script)
    argv = [b"python", b"/data/data/com.termux/files/usr/bin/python", script.encode(), b""]
    (directory / "cmdline").write_bytes(b"\0".join(argv))
    assert cutover.check_process(root, proc, name, script, CHANNEL, retired=True) == ["process_unverified"]
    (directory / "exe").symlink_to("/data/data/com.termux/files/usr/bin/python3.13")
    assert cutover.check_process(root, proc, name, script, CHANNEL, retired=True) == []
    (directory / "environ").write_bytes(b"BTC_NOTIFICATION_CHANNEL=LINE\0")
    assert cutover.check_process(root, proc, name, script, CHANNEL, retired=False) == [
        "wrong_notification_mode", "alert_channel_mismatch",
    ]


@pytest.mark.parametrize("executable", [
    None,
    b"/tmp/python3.13",
    b"/data/data/com.termux/files/usr/bin/bash",
    b"/data/data/com.termux/files/usr/bin/sub/python3.13",
    b"/data/data/com.termux/files/usr/bin/../python3.13",
    b"/data/data/com.termux/files/usr/bin/python3.13 (deleted)",
])
def test_rewritten_argv_requires_native_executable(tmp_path: Path, executable: bytes | None) -> None:
    script = "scripts/run_binance_testnet_auto.py"
    args = [b"python", b"/data/data/com.termux/files/usr/bin/python", script.encode()]
    assert not cutover.matches_process(args, tmp_path, script, executable=executable)


def test_rewritten_argv_rejects_wrong_script(tmp_path: Path) -> None:
    script = "scripts/run_binance_testnet_auto.py"
    args = [b"python", b"/data/data/com.termux/files/usr/bin/python", b"/tmp/" + script.encode()]
    exe = b"/data/data/com.termux/files/usr/bin/python3.13"
    assert not cutover.matches_process(args, tmp_path, script, executable=exe)
