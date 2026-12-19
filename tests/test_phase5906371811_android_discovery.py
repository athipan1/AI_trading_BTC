import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading import android_boundary as boundary


@pytest.mark.parametrize(("error", "status"), [
    (PermissionError(), "PERMISSION_DENIED"),
    (FileNotFoundError(), "COMMAND_UNAVAILABLE"),
    (subprocess.TimeoutExpired("pm", 5), "TIMEOUT"),
    (OSError(), "UNVERIFIED"),
])
def test_probe_errors(monkeypatch: pytest.MonkeyPatch, error: Exception, status: str) -> None:
    monkeypatch.setattr(boundary.subprocess, "run", Mock(side_effect=error))
    assert boundary.observe("getenforce") == boundary.Observation(status)


def test_denied_diagnostic_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    result = subprocess.CompletedProcess([], 1, "", "Permission denied secret-value")
    monkeypatch.setattr(boundary.subprocess, "run", Mock(return_value=result))
    assert boundary.observe("getenforce") == boundary.Observation("PERMISSION_DENIED")


def test_pm_fixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = Mock(return_value=subprocess.CompletedProcess(
        [], 0, "feature:android.software.managed_users", "",
    ))
    monkeypatch.setattr(boundary.subprocess, "run", runner)
    monkeypatch.setenv("BINANCE_FUTURES_OBSERVER_API_SECRET", "secret")
    monkeypatch.setenv("ANDROID_ROOT", "/untrusted")
    result = boundary.observe("pm", "list", "features")
    assert boundary.feature(result.value, "android.software.managed_users") == "ADVERTISED"
    assert runner.call_args.kwargs["env"] == {
        "PATH": "/system/bin", "LANG": "C", "ANDROID_ROOT": "/system", "ANDROID_DATA": "/data",
    }


def test_arbitrary_command_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = Mock()
    monkeypatch.setattr(boundary.subprocess, "run", runner)
    assert boundary.observe("sh", "-c", "id").status == "UNSUPPORTED"
    runner.assert_not_called()


@pytest.mark.parametrize(("mode", "prototype", "candidate"), [
    (None, True, False),
    ("Permissive", False, False),
    ("Disabled", False, False),
    ("Enforcing", True, True),
])
def test_separate_prototype_and_authority(
    monkeypatch: pytest.MonkeyPatch, mode: str | None, prototype: bool, candidate: bool,
) -> None:
    monkeypatch.setattr(boundary, "native_android", lambda: True)
    monkeypatch.setattr(boundary.os, "getuid", lambda: 10400)
    monkeypatch.setattr(boundary.os, "geteuid", lambda: 10400)
    values = {"ro.build.version.sdk": "36", "ro.product.cpu.abi": "arm64-v8a"}
    monkeypatch.setattr(boundary, "query", lambda *args: values.get(args[-1]))
    monkeypatch.setattr(boundary, "process_domain", lambda: "untrusted_app")
    monkeypatch.setattr(boundary, "observe", lambda *args: boundary.Observation(
        "PERMISSION_DENIED" if mode is None else "OBSERVED", mode,
    ))
    result = boundary.audit()
    assert result["prototype_compatible"] is prototype
    assert result["companion_candidate"] is candidate
    assert result["selinux_domain"] == "untrusted_app"
    for key, value in result.items():
        if key.endswith(("_authorized", "_verified", "_sent")):
            assert value is False


def test_context_parser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Substitute a synthetic proc file; never inspect another process.
    path = tmp_path / "context"
    path.write_bytes(b"u:r:untrusted_app:s0:c144,c257\x00")
    monkeypatch.setattr(boundary, "Path", lambda _: path)
    assert boundary.process_domain() == "untrusted_app"
    path.write_bytes(b"invalid secret")
    assert boundary.process_domain() is None
