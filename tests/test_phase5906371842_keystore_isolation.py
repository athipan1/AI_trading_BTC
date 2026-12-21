"""Static and artifact guards for the offline two-UID synthetic challenge."""

from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from scripts import verify_android_gateway_apk as apkcheck

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"
NS = "{http://schemas.android.com/apk/res/android}"


@pytest.mark.parametrize("module", ["app", "probe"])
def test_only_expected_components_no_permissions_or_shared_uid(module):
    manifest = ElementTree.parse(ROOT / module / "src/main/AndroidManifest.xml").getroot()
    assert manifest.get(NS + "sharedUserId") is None
    assert [child.tag for child in manifest] == ["queries", "application"]
    queries = manifest.find("queries")
    assert queries is not None
    peer = apkcheck.PROBE_PACKAGE if module == "app" else apkcheck.PACKAGE
    expected_queries = [("package", peer)]
    if module == "app":
        expected_queries.append(("package", "com.termux"))
    assert [(node.tag, node.get(NS + "name")) for node in queries] == expected_queries
    app = manifest.find("application")
    assert app is not None
    assert app.get(NS + "allowBackup") == "false"
    assert app.get(NS + "usesCleartextTraffic") == "false"
    expected_components = ["service", "service", "activity"] if module == "app" else ["activity"]
    assert [child.tag for child in app] == expected_components
    if module == "app":
        private, service = app.findall("service")
        assert private.attrib == {
            NS + "name": ".TermuxDiagnosticService", NS + "exported": "false",
            NS + "process": ":private_diagnostic",
        }
        assert not list(private)
        assert service is not None
        assert service.attrib == {
            NS + "name": "org.aitrading.gateway.prototype.SyntheticBinderService",
            NS + "exported": "true",
        }
        assert not list(service)
    activity = app.find("activity")
    assert activity is not None
    assert activity.get(NS + "exported") == "true"
    assert [node.get(NS + "name") for node in activity.iter("action")] == ["android.intent.action.MAIN"]
    assert not list(activity.iter("data"))


def test_distinct_packages_and_shared_sources():
    for module, package in (("app", apkcheck.PACKAGE), ("probe", apkcheck.PROBE_PACKAGE)):
        config = (ROOT / module / "build.gradle.kts").read_text()
        assert f'applicationId = "{package}"' in config
        assert "isDebuggable = false" in config
        assert "versionCode = 15" in config
        assert "../shared/src/main/java" in config
    assert apkcheck.PACKAGE != apkcheck.PROBE_PACKAGE


def test_challenge_only_input_and_no_authority():
    sources = list(ROOT.glob("*/src/main/**/*.kt"))
    assert sources
    for path in sources:
        code = path.read_text()
        for forbidden in ("java.net", "okhttp", "HttpURLConnection", "getIntent(", "getStringExtra",
                          "ClipboardManager", "System.getenv"):
            assert forbidden not in code
        if path.name not in (
            "SyntheticBinderService.kt", "BinderClientPanel.kt", "TermuxDiagnosticService.kt",
            "PrivateKernelPanel.kt",
        ):
            assert "android.content.Intent" not in code
        if path.name != "ChallengePanel.kt":
            assert "EditText" not in code
    panel = next(ROOT.rglob("ChallengePanel.kt")).read_text()
    assert "ChallengeToken.decode(token, role.peer)" in panel
    assert "input.text.clear()" in panel
    assert "ChallengeToken.acceptsInput(candidate, role.peer)" in panel
    assert "isSaveEnabled = false" in panel
    challenge = next(ROOT.rglob("KeystoreChallenge.kt")).read_text()
    assert "store.getKey(role.peer.ownerAlias, null) == null" in challenge
    assert "localKey(store, role.peer.ownerAlias)" not in challenge
    assert "btc-prototype-canary-v1" not in challenge
    assert 'catch (_: AEADBadTagException)' in challenge
    assert '"DECRYPTED_UNEXPECTED"' in challenge
    assert '"UNVERIFIED"' in challenge
    for module in ("app", "probe"):
        activity = next((ROOT / module).rglob("MainActivity.kt")).read_text()
        assert "Cross-UID Keystore: UNVERIFIED" in activity
        assert "Deployment: BLOCKED" in activity


@pytest.mark.parametrize("kind,package", [("gateway", apkcheck.PACKAGE), ("probe", apkcheck.PROBE_PACKAGE)])
def test_v5_apk_roles_and_markers(tmp_path, kind, package):
    apk = tmp_path / "synthetic.apk"
    source = 'versionCode = 5\nversionName = "0.5-prototype"'
    badging = f"package: name='{package}' versionCode='5' versionName='0.5-prototype'"
    markers = apkcheck.MARKERS + apkcheck.NAMESPACE_MARKERS + apkcheck.CHALLENGE_MARKERS
    if kind == "probe":
        markers = apkcheck.CHALLENGE_MARKERS + (b"Deployment: BLOCKED", b"Cross-UID Keystore: UNVERIFIED")
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b"\x00".join(apkcheck.MARKERS + apkcheck.NAMESPACE_MARKERS))
    with pytest.raises(ValueError):
        apkcheck.verify(apk, badging, source, "a" * 40, kind)
    with ZipFile(apk, "w") as archive:
        archive.writestr("classes.dex", b"\x00".join(markers))
    assert apkcheck.verify(apk, badging, source, "a" * 40, kind)["role"] == kind
    with pytest.raises(ValueError):
        apkcheck.verify(apk, badging, source, "a" * 40, "probe" if kind == "gateway" else "gateway")
