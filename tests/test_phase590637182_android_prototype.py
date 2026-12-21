"""Static security invariants for the isolated synthetic Android module."""
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"
NS = "{http://schemas.android.com/apk/res/android}"


def test_manifest_has_no_permissions_and_only_gated_ipc() -> None:
    manifest = ElementTree.parse(ROOT / "app/src/main/AndroidManifest.xml").getroot()
    assert not any(node.tag.startswith("uses-permission") for node in manifest)
    app = manifest.find("application")
    assert app is not None
    assert app.get(NS + "allowBackup") == "false"
    assert app.get(NS + "usesCleartextTraffic") == "false"
    assert app.get(NS + "debuggable") is None
    assert "isDebuggable = false" in (ROOT / "app/build.gradle.kts").read_text()
    assert [node.tag for node in app] == ["service", "service", "activity"]
    private, service = app.findall("service")
    assert private.attrib == {
            NS + "name": ".TermuxDiagnosticService", NS + "exported": "false",
            NS + "process": ":private_diagnostic",
        }
    assert not list(private)
    assert service is not None
    assert service.get(NS + "name") == "org.aitrading.gateway.prototype.SyntheticBinderService"
    assert service.get(NS + "exported") == "true"
    assert not list(service)
    activity = app.find("activity")
    assert activity is not None
    assert activity.get(NS + "exported") == "true"
    assert [node.get(NS + "name") for node in activity.iter("action")] == ["android.intent.action.MAIN"]
    assert not list(activity.iter("data"))


def test_no_network_or_credential_input() -> None:
    sources = "\n".join(p.read_text() for p in (ROOT / "app/src/main").rglob("*.kt"))
    for forbidden in ("java.net", "okhttp", "HttpURLConnection", "getIntent(", "EditText", "getStringExtra"):
        assert forbidden not in sources
    assert "AndroidKeyStore" in sources
    assert "noBackupFilesDir" in sources
    assert "SecureRandom()" in sources


def test_policy_authority_remains_false() -> None:
    policy = next(ROOT.rglob("ObserverPolicy.kt")).read_text()
    for flag in (
        "credential_containment_verified", "external_fence_verified", "observer_read_only_verified",
        "independent_uid_verified", "deployment_authorized", "full_hermes_authorized",
        "submit_authorized", "restart_authorized", "stop_authorized", "handoff_authorized",
        "order_sent", "signal_sent",
    ):
        assert f'"{flag}":false' in policy
