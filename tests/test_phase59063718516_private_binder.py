"""Private service reachability probe must never send a transaction."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_private_probe_has_no_transaction_authority():
    source = next(ROOT.rglob("BinderClientPanel.kt")).read_text()
    probe = source.split("private fun testPrivate()", 1)[1].split("    init {", 1)[0]
    for forbidden in ("transact(", "Parcel.obtain", "startService(", "NativeBinderGate"):
        assert forbidden not in probe
    for marker in ("FAILED_EXPORTED", "FAILED_CONNECTED", "FAILED_NULL_BINDING",
                   "UNVERIFIED_BIND_FALSE", "SECURITY_EXCEPTION_DENIED",
                   "FAILED_BIND_ACCEPTED_NO_CALLBACK", "peer.matches", "info.exported"):
        assert marker in probe
    assert "privateConnection?.let { finishPrivate" in source


def test_private_service_rejects_invalid_requests():
    service = next(ROOT.rglob("TermuxDiagnosticService.kt")).read_text()
    for marker in ("Binder.getCallingUid() != Process.myUid()", "code != IBinder.FIRST_CALL_TRANSACTION",
                   "reply == null", "flags != 0", "data.dataSize() != 0", "data.hasFileDescriptors()"):
        assert marker in service
    assert service.index("return false") < service.index("reply.writeString")
