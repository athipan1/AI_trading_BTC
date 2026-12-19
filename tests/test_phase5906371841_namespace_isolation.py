"""Namespace diagnostics distinguish absence from denial without granting authority."""

import errno
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import android_gateway_namespace as ns
from scripts import verify_android_gateway_apk as apkcheck
from scripts.android_gateway_canary import local_marker

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("code", "expected"),
    [(errno.ENOENT, "UNVERIFIED"), (errno.EACCES, "DENIED"),
     (errno.EPERM, "DENIED"), (errno.EIO, "UNVERIFIED"), (errno.ELOOP, "UNVERIFIED")],
)
def test_errno_never_promotes_absence(monkeypatch, code, expected):
    def fail(*args):
        raise OSError(code, "synthetic")

    monkeypatch.setattr(ns.os, "open", fail)
    assert ns.open_evidence(Path("canary")) == {"result": expected, "errno": errno.errorcode[code]}


def test_owner_and_negative_controls(tmp_path):
    local = tmp_path / "local"
    other = tmp_path / "other"
    assert local_marker(local)
    assert local_marker(other)
    assert ns.owner_alias(local, local)["verified"]
    assert not ns.owner_alias(other, local)["verified"]
    assert ns.open_evidence(local) == {"result": "OPENED_UNEXPECTED", "errno": "NONE"}
    assert ns.open_evidence(tmp_path / "missing") == {"result": "UNVERIFIED", "errno": "ENOENT"}


def test_mountinfo_only_selected_metadata():
    lines = [
        "1 0 0:1 / /data/data rw - tmpfs tmpfs rw\n",
        "2 1 0:2 / /data/data/com.termux rw - f2fs device rw\n",
        "3 1 0:3 / /unrelated/private rw - ext4 secret rw\n",
        "malformed",
    ]
    assert ns.selected_mounts(lines) == [
        {"path": "/data/data", "fs": "tmpfs"},
        {"path": "/data/data/com.termux", "fs": "f2fs"},
    ]


def test_v4_requires_diagnostic_markers(tmp_path):
    apk = tmp_path / "test.apk"
    source = 'versionCode = 4\nversionName = "0.4-prototype"'
    badging = "package: name='org.aitrading.gateway.prototype' versionCode='4' versionName='0.4-prototype'"
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b"\x00".join(apkcheck.MARKERS))
    with pytest.raises(ValueError):
        apkcheck.verify(apk, badging, source, "a" * 40)
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b"\x00".join(apkcheck.MARKERS + apkcheck.NAMESPACE_MARKERS))
    assert apkcheck.verify(apk, badging, source, "a" * 40)["version_code"] == 4


def test_gateway_remains_fail_closed():
    root = ROOT / "deploy/android_gateway/app/src/main"
    probe = next(root.rglob("IsolationProbe.kt")).read_text()
    ui = next(root.rglob("MainActivity.kt")).read_text()
    assert 'OsConstants.ENOENT -> "ENOENT"' in probe
    assert 'ProbeResult.UNVERIFIED' in probe
    assert 's.st_dev == local.st_dev && s.st_ino == local.st_ino' in probe
    assert 'Os.readlink("/proc/self/ns/mnt")' in probe
    assert 'Cross-UID Keystore: UNVERIFIED' in ui
    assert 'Independent UID: UNVERIFIED' in ui
    assert 'Deployment: BLOCKED' in ui
