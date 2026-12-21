"""Binder v7 architecture guards; device identity and transport require on-device evidence."""
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import verify_android_binder_manifest as manifest
from scripts import verify_android_gateway_apk as apkcheck

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"
TREE = """
E: manifest (line=1)
  E: application (line=2)
    E: service (line=3)
      A: android:name(0x01010003)="org.aitrading.gateway.prototype.SyntheticBinderService" (Raw: "x")
      A: android:exported(0x01010010)=(type 0x12)0xffffffff
    E: service (line=4)
      A: android:name(0x01010003)="org.aitrading.gateway.prototype.TermuxDiagnosticService"
      A: android:exported(0x01010010)=(type 0x12)0x0
      A: android:process(0x01010011)=":private_diagnostic"
    E: activity (line=5)
      A: android:name(0x01010003)="example"
""".strip()


def test_merged_manifest_exact_service():
    manifest.verify("app", TREE)
    probe = TREE[:TREE.index("    E: service")] + TREE[TREE.index("    E: activity"):]
    manifest.verify("probe", probe)
    with pytest.raises(ValueError):
        manifest.verify("probe", TREE)


@pytest.mark.parametrize("tree", [
    TREE.replace(":private_diagnostic", ":other"),
    TREE.replace("SyntheticBinderService", "OtherService"),
    TREE.replace("0x0\n", "0xffffffff\n"),
    TREE.replace("TermuxDiagnosticService", "SyntheticBinderService"),
    TREE.replace("0xffffffff", "0x0"),
    TREE.replace("    E: activity", "    E: receiver\n    E: activity"),
    TREE.replace("    E: activity", "    E: service\n    E: activity"),
    TREE.replace("    E: activity", "      E: intent-filter\n    E: activity"),
    TREE + "\n  A: android:sharedUserId=x",
])
def test_merged_manifest_rejects_unexpected(tree):
    with pytest.raises(ValueError):
        manifest.verify("app", tree)


@pytest.mark.parametrize("kind", ["gateway", "probe"])
def test_v7_requires_binder_markers(tmp_path, kind):
    apk = tmp_path / "synthetic.apk"
    package = apkcheck.PACKAGE if kind == "gateway" else apkcheck.PROBE_PACKAGE
    source = 'versionCode = 7\nversionName = "0.7-prototype"'
    badging = f"package: name='{package}' versionCode='7' versionName='0.7-prototype'"
    if kind == "gateway":
        old = apkcheck.MARKERS + apkcheck.NAMESPACE_MARKERS + apkcheck.CHALLENGE_MARKERS
        new = apkcheck.BINDER_GATEWAY_MARKERS
    else:
        old = apkcheck.CHALLENGE_MARKERS + (b"Deployment: BLOCKED", b"Cross-UID Keystore: UNVERIFIED")
        new = apkcheck.BINDER_PROBE_MARKERS
    for markers, success in [(old, False), (old + new, True)]:
        with ZipFile(apk, "w") as archive:
            archive.writestr("classes.dex", b" ".join(markers))
        if success:
            assert apkcheck.verify(apk, badging, source, "a" * 40, kind)["version_code"] == 7
        else:
            with pytest.raises(ValueError):
                apkcheck.verify(apk, badging, source, "a" * 40, kind)


def test_binder_is_narrow_and_old_socket_retired():
    service = next(ROOT.rglob("SyntheticBinderService.kt")).read_text()
    client = next(ROOT.rglob("BinderClientPanel.kt")).read_text()
    peer = next(ROOT.rglob("PinnedPeer.kt")).read_text()
    gateway = next((ROOT / "app").rglob("MainActivity.kt")).read_text()
    assert "Binder.getCallingUid()" in service
    assert "approved.matches(context, uid)" in service
    assert "data.hasFileDescriptors()" in service
    assert "data.dataSize() > 512" in service
    assert "data.enforceInterface(BinderWire.descriptor)" in service
    assert "data.dataAvail() == BinderWire.requestSize * 4" in service
    assert "if (issued || data.dataAvail() != 0)" in service
    assert "BinderWire.domain" in service
    assert "key.fill(0)" in service and "key.fill(0)" in client
    assert "Intent().setComponent(ComponentName(peer.name, BinderWire.service))" in client
    assert "peer.matches(activity, peer.uid)" in client
    assert "BinderWire.verify(" in client
    assert "Termux integration: UNVERIFIED" in client
    assert "apkContentsSigners" in peer and "getPackagesForUid(uid)" in peer
    assert "LocalTransportPanel(this, parent)" not in gateway
    assert "NativeBinderPanel(this, parent)" in gateway
    assert "Deployment: BLOCKED" in gateway
