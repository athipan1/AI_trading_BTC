"""Static diagnostic guards; actual Binder behavior requires Android device tests."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_synchronous_flags_and_existing_guards():
    service = next(ROOT.rglob("SyntheticBinderService.kt")).read_text()
    assert "BinderTransactionPolicy.isSynchronous(flags)" in service
    assert "flags != 0" not in service
    assert "reply == null" in service
    assert "approved.matches(context, uid)" in service
    assert "data.hasFileDescriptors()" in service
    assert "NOT_ARMED" in service
    assert "Binder diagnostic:" in service


def test_client_reports_fixed_stages_without_exception_payload():
    client = next(ROOT.rglob("BinderClientPanel.kt")).read_text()
    for stage in ("HANDSHAKE_TRANSACTION", "REPLY_BOUNDS", "REPLY_EXCEPTION",
                  "REPLY_DECODE", "POST_IDENTITY", "RETURNED_FALSE"):
        assert stage in client
    assert "e.message" not in client
    assert "printStackTrace" not in client
    assert "Deployment: BLOCKED" in client
