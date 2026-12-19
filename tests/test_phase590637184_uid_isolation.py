"""Fail-closed synthetic isolation and APK provenance regressions."""

import errno
import re
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import android_gateway_canary as canary
from scripts import verify_android_gateway_apk as apkcheck

ROOT = Path(__file__).resolve().parents[1]
SOURCE = 'versionCode = 3\nversionName = "0.3-prototype"'
BADGING = "package: name='org.aitrading.gateway.prototype' versionCode='3' versionName='0.3-prototype'"
COMMIT = "a" * 40


@pytest.mark.parametrize(
    ("error", "expected"),
    [(errno.EACCES, "DENIED"), (errno.EPERM, "DENIED"), (errno.ENOENT, "UNVERIFIED"),
     (errno.EIO, "UNVERIFIED"), (errno.ELOOP, "UNVERIFIED")],
)
def test_probe_errors(monkeypatch, error, expected):
    def fail(*args):
        raise OSError(error, "synthetic")

    monkeypatch.setattr(canary.os, "open", fail)
    assert canary.probe_open(canary.GATEWAY) == expected


def test_opened_is_not_pass(tmp_path):
    path = tmp_path / "marker"
    path.write_bytes(b"synthetic")
    assert canary.probe_open(path) == "OPENED_UNEXPECTED"


def test_marker_created_and_never_overwritten(tmp_path):
    path = tmp_path / "marker"
    assert canary.local_marker(path)
    assert canary.local_marker(path)
    path.write_bytes(b"unexpected")
    assert not canary.local_marker(path)
    assert path.read_bytes() == b"unexpected"


def test_symlink_is_not_followed(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"unchanged")
    path = tmp_path / "marker"
    path.symlink_to(target)
    with pytest.raises(OSError):
        canary.local_marker(path)
    assert target.read_bytes() == b"unchanged"


def test_apk_provenance_and_mismatch(tmp_path):
    apk = tmp_path / "test.apk"
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b"\x00".join(apkcheck.MARKERS))
    report = apkcheck.verify(apk, BADGING, SOURCE, COMMIT)
    assert report["checkout_sha"] == COMMIT
    assert report["version_code"] == 3
    assert len(report["apk_sha256"]) == 64
    for badging in (BADGING.replace("'3'", "'2'"), BADGING.replace("0.3", "0.2"),
                    BADGING.replace("org.aitrading", "org.other"), ""):
        with pytest.raises(ValueError):
            apkcheck.verify(apk, badging, SOURCE, COMMIT)
    with pytest.raises(ValueError):
        apkcheck.verify(apk, BADGING, SOURCE, "invalid")


def test_missing_security_markers_rejected(tmp_path):
    apk = tmp_path / "test.apk"
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", apkcheck.MARKERS[0])
    with pytest.raises(ValueError):
        apkcheck.verify(apk, BADGING, SOURCE, COMMIT)


def has_os_payload_read(source: str) -> bool:
    # Match the actual payload-reading calls, not metadata-only Os.readlink().
    return re.search(r"\bOs\s*\.\s*(?:read|pread|readv|preadv)\s*\(", source) is not None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('Os.readlink("/proc/self/ns/mnt")', False),
        ("Os.read(fd, buffer, 0, size)", True),
        ("Os . read (fd, buffer, 0, size)", True),
        ("Os.pread(fd, buffer, 0, size, 0)", True),
        ("Os.readv(fd, buffers, offsets, counts)", True),
        ("Os.preadv(fd, buffers, offsets, counts, 0)", True),
        ("android.system.Os.read(fd, buffer, 0, size)", True),
    ],
)
def test_payload_read_detector_distinguishes_metadata(source, expected):
    assert has_os_payload_read(source) is expected


def test_android_probe_and_ui_still_fail_closed():
    root = ROOT / "deploy/android_gateway/app/src/main"
    probe = next(root.rglob("IsolationProbe.kt")).read_text()
    ui = next(root.rglob("MainActivity.kt")).read_text()
    vault = next(root.rglob("CanaryVault.kt")).read_text()
    assert "Os.open" in probe
    assert not has_os_payload_read(probe)
    assert "O_NOFOLLOW" in probe
    assert "OsConstants.EACCES" in probe and "OsConstants.EPERM" in probe
    assert "ProbeResult.UNVERIFIED" in probe
    assert "Independent UID: UNVERIFIED" in ui
    assert "Deployment: BLOCKED" in ui
    assert "AEADBadTagException" in vault
    assert "exported == null" in vault
