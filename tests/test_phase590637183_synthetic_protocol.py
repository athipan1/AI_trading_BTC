"""Preserve the offline prototype boundary."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_protocol_reuses_policy_without_external_transport() -> None:
    source = next(ROOT.rglob("SyntheticSession.kt")).read_text()
    assert "ObserverPolicy.accepts(operation)" in source
    assert "ObserverPolicy.dispatch(operation)" in source
    assert "HmacSHA256" in source
    assert "MessageDigest.isEqual" in source
    assert "key.fill(0)" in source
    for forbidden in ("java.net", "android.content.Intent", "Binance", "System.getenv"):
        assert forbidden not in source


def test_ui_keeps_authority_blocked() -> None:
    source = next((ROOT / "app").rglob("MainActivity.kt")).read_text()
    assert "SyntheticSession.selfTest()" in source
    assert "Deployment: BLOCKED" in source
    assert "Independent UID: UNVERIFIED" in source
    assert "WindowInsets.Type.systemBars()" in source
