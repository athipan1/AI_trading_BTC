import subprocess
from unittest.mock import Mock

import pytest

from app.auto_trading import android_boundary as boundary


@pytest.fixture
def device(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, ...], str]:
    values = {
        ("getprop", "ro.build.version.sdk"): "35",
        ("getprop", "ro.product.cpu.abi"): "arm64-v8a",
        ("getenforce",): "Enforcing",
        ("pm", "list", "features"): "feature:android.software.managed_users",
    }
    monkeypatch.setattr(boundary, "native_android", lambda: True)
    monkeypatch.setattr(boundary.os, "getuid", lambda: 10123)
    monkeypatch.setattr(boundary.os, "geteuid", lambda: 10123)
    monkeypatch.setattr(boundary, "query", lambda *args: values.get(args))
    monkeypatch.setattr(boundary, "observe", lambda *args: boundary.Observation("OBSERVED", values.get(args)))
    monkeypatch.setattr(boundary, "process_domain", lambda: "untrusted_app")
    return values


def test_candidate_not_authority(device: dict[tuple[str, ...], str]) -> None:
    result = boundary.audit()
    assert result["companion_candidate"] is True
    assert result["managed_users"] == "ADVERTISED"
    assert result["work_profile_verified"] is False
    for key, value in result.items():
        if key.endswith(("_authorized", "_verified", "_sent")):
            assert value is False


@pytest.mark.parametrize(("args", "value"), [
    (("getprop", "ro.build.version.sdk"), "22"),
    (("getprop", "ro.build.version.sdk"), "invalid"),
    (("getenforce",), "Permissive"),
    (("getenforce",), "Permission denied"),
    (("getprop", "ro.product.cpu.abi"), "unknown"),
])
def test_incomplete_device(
    device: dict[tuple[str, ...], str], args: tuple[str, ...], value: str,
) -> None:
    device[args] = value
    assert boundary.audit()["companion_candidate"] is False


def test_non_native_does_not_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(boundary, "native_android", lambda: False)
    query = Mock(side_effect=AssertionError("unexpected query"))
    monkeypatch.setattr(boundary, "query", query)
    assert boundary.audit()["companion_candidate"] is False
    query.assert_not_called()


def test_root_not_candidate(device: dict[tuple[str, ...], str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(boundary.os, "getuid", lambda: 0)
    monkeypatch.setattr(boundary.os, "geteuid", lambda: 0)
    assert boundary.audit()["companion_candidate"] is False


def test_feature_unknown() -> None:
    assert boundary.feature("Permission denied", "android.software.managed_users") == "UNVERIFIED"


def test_query_clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = Mock(return_value=subprocess.CompletedProcess([], 0, "35\n", "secret"))
    monkeypatch.setattr(boundary.subprocess, "run", runner)
    monkeypatch.setenv("BINANCE_FUTURES_OBSERVER_API_SECRET", "secret")
    assert boundary.query("getprop", "ro.build.version.sdk") == "35"
    args, kwargs = runner.call_args
    assert args[0] == ["/system/bin/getprop", "ro.build.version.sdk"]
    assert kwargs["env"] == {"PATH": "/system/bin", "LANG": "C"}
    assert kwargs["timeout"] == 5


def test_query_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        boundary.subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("pm", 5)),
    )
    assert boundary.query("pm", "list", "features") is None
