"""Private process death and worker lifecycle regression guards."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_private_death_is_process_scoped():
    service = next(ROOT.rglob("TermuxDiagnosticService.kt")).read_text()
    assert "intent?.action == DEATH_TEST" in service
    assert service.count('Application.getProcessName() == packageName + ":private_diagnostic"') == 2
    assert "Process.killProcess(Process.myPid())" in service
    assert "PrivateTransactionPolicy.accepts(Binder.getCallingUid(), Process.myUid()," in service
    assert "code, reply != null, flags, data.dataSize(), data.hasFileDescriptors()" in service


def test_worker_and_death_monitoring():
    panel = next(ROOT.rglob("PrivateKernelPanel.kt")).read_text()
    for marker in ("lease.acquire()", "lease.startWorker()", "lease.finishWorker()", "lease.finishSession()",
                   "binder.linkToDeath", "unlinkToDeath", "unbindService", "removeCallbacks",
                   "PrivateKernelIdentity.matches", "if (!deathTest) finish"):
        assert marker in panel
    assert "Process.killProcess" not in panel
    assert "Termux integration: UNVERIFIED" in panel
