"""Owner dispatch wiring and no new authority."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_owner_dispatch_is_local_and_synthetic():
    source = next(ROOT.rglob("PrivateTransactionSelfTest.kt")).read_text()
    for marker in ("endpoint.onTransact", "SYNTHETIC_OWNER_TEST", "Simulated foreign UID policy only",
                   "Wrong code", "Unexpected payload", "Invalid flags", "Null reply",
                   "File descriptor payload", "Recovery after rejection", "data.recycle()",
                   "pipe[0].close()", "pipe[1].close()", "Kernel Binder transport: UNVERIFIED"):
        assert marker in source
    for forbidden in ("bindService(", "transact(", "TermuxIdentityDiagnostic", "NativeBinderGate"):
        assert forbidden not in source
    activity = next((ROOT / "app").rglob("MainActivity.kt")).read_text()
    assert "setOnClickListener { ownerStatus.text = PrivateTransactionSelfTest.run() }" in activity
