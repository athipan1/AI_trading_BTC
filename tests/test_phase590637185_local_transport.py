"""Native client wire vectors and manifest/provenance guards."""
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import android_gateway_local_transport as wire
from scripts import verify_android_gateway_apk as apkcheck

ROOT = Path(__file__).resolve().parents[1]
SID = bytes(range(16))
KEY = bytes(range(32))
NONCE = bytes(range(16, 32))
PAIR = f"BTC-LS6:{SID.hex()}:10453:10400:{KEY.hex()}"


def test_cross_language_known_answer():
    raw = wire.request(KEY, SID, 1, NONCE)
    assert raw.hex() == (
        "0000000000000001101112131415161718191a1b1c1d1e1f01"
        "2fd57f279ac2126395a4a3d8f743c2de0dc383629e8ed00dffa2d58ffca95f13"
    )
    response = bytes.fromhex("01f5ba66aaf81224e831a66949963cacb536742c24e3a7669992475406f6d126dc")
    assert wire.verify_response(KEY, SID, raw, response)
    assert not wire.verify_response(KEY, SID, wire.request(KEY, SID, 2, NONCE), response)
    assert not wire.verify_response(KEY, SID, raw, response[:-1])
    assert not wire.verify_response(KEY, SID, raw, response[:-1] + b"\x00")
    assert not wire.verify_response(KEY, bytes(16), raw, response)


@pytest.mark.parametrize("code", [PAIR + "x", " " + PAIR, PAIR.replace("10400", "10453"),
                                  PAIR.replace("10400", "0"), PAIR.replace("10400", "9999999999")])
def test_bad_pairing_rejected(code):
    with pytest.raises(ValueError):
        wire.parse_pairing(code)


def test_pairing_and_uid_mismatch(monkeypatch):
    assert wire.parse_pairing(PAIR) == (SID, 10453, 10400, KEY)
    monkeypatch.setattr(wire.os, "getuid", lambda: 10401)
    with pytest.raises(PermissionError):
        wire.run(PAIR)


def test_v6_apk_requires_transport_markers(tmp_path):
    apk = tmp_path / "gateway.apk"
    source = 'versionCode = 6\nversionName = "0.6-prototype"'
    badging = f"package: name='{apkcheck.PACKAGE}' versionCode='6' versionName='0.6-prototype'"
    old = apkcheck.MARKERS + apkcheck.NAMESPACE_MARKERS + apkcheck.CHALLENGE_MARKERS
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b" ".join(old))
    with pytest.raises(ValueError):
        apkcheck.verify(apk, badging, source, "a" * 40)
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b" ".join(old + apkcheck.TRANSPORT_MARKERS))
    assert apkcheck.verify(apk, badging, source, "a" * 40)["version_code"] == 6


def test_local_socket_boundary():
    root = ROOT / "deploy/android_gateway/app/src/main"
    panel = next(root.rglob("LocalTransportPanel.kt")).read_text()
    session = next(root.rglob("LocalTransportSession.kt")).read_text()
    assert "LocalServerSocket(name)" in panel
    assert "peer.peerCredentials.uid" in panel
    assert 'getApplicationInfo("com.termux", 0)' in panel
    assert "ancillaryFileDescriptors" in panel
    assert "ObserverPolicy.accepts(operation)" in session
    assert "MessageDigest.isEqual" in session
    assert "key.fill(0)" in session
    assert "Local transport:" in panel
    assert "Deployment: BLOCKED" in panel
