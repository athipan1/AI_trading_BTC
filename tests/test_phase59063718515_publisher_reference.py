"""Ensure publisher reference cannot become IPC authority."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_reference_is_display_only():
    for path in ROOT.rglob("*.kt"):
        if "/src/main/" not in path.as_posix():
            continue
        if path.name not in ("PublisherReference.kt", "TermuxIdentityDiagnostic.kt"):
            assert "PublisherReference" not in path.read_text()
    diagnostic = next(ROOT.rglob("TermuxIdentityDiagnostic.kt")).read_text()
    assert "PublisherReference.classify(current)" in diagnostic
    assert "Publisher trust: UNVERIFIED" in diagnostic
    assert "Transport feasibility: UNVERIFIED" in diagnostic
    assert "Deployment: BLOCKED" in diagnostic
