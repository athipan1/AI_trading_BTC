"""Static guards for informational Termux install source diagnostics."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_diagnostic_is_informational():
    code = next(ROOT.rglob("TermuxIdentityDiagnostic.kt")).read_text()
    for marker in (
        "getInstallSourceInfo", "installingPackageName", "initiatingPackageName",
        "signingCertificateHistory", "apkContentsSigners", "getPackagesForUid",
        "Publisher trust: UNVERIFIED", "Binder identity: UNVERIFIED", "Deployment: BLOCKED",
    ):
        assert marker in code
    for forbidden in ("NativeBinderGate", "PinnedPeer", "bindService(", "startService("):
        assert forbidden not in code


def test_reference_is_not_authority():
    code = next(ROOT.rglob("TermuxDiagnosticPolicy.kt")).read_text()
    assert "OBSERVED_MATCH (NOT TRUSTED)" in code
    assert "NO_MATCH (NOT TRUSTED)" in code
    assert 'packages == listOf("com.termux") && signers == 1 && !shared' in code
