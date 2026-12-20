"""Static wiring guards; JVM tests exercise the session, device tests exercise Binder."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_version_pair():
    for module in ("app", "probe"):
        assert f"versionCode = {10 if module == 'app' else 9}" in (ROOT / module / "build.gradle.kts").read_text()
        assert f"0.{10 if module == 'app' else 9}-prototype" in next((ROOT / module).rglob("MainActivity.kt")).read_text()


def test_terminal_cleanup_and_generation():
    s = next(ROOT.rglob("SyntheticBinderService.kt")).read_text()
    for marker in ("generation++", "generation == epoch", "session?.close()",
                   "secret?.fill(0)", "id?.fill(0)", "session = null",
                   "pin = null", 'stop("SERVICE_DESTROYED")',
                   'report.replaceFirst("Binder IPC: ARMED"',
                   'stop(if (active.remaining() <= 0) "EXPIRED" else "EXHAUSTED")'):
        assert marker in s


def test_ui_refresh_cleanup():
    s = next(ROOT.rglob("NativeBinderPanel.kt")).read_text()
    assert "handler.postDelayed(this, 500)" in s
    assert "handler.removeCallbacks(ticker)" in s
    assert "NativeBinderGate.stop(); refresh()" in s
