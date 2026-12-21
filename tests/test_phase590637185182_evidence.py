from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "deploy/android_gateway"


def test_evidence_is_private_and_policy_independent():
    service = next(ROOT.rglob("TermuxDiagnosticService.kt")).read_text()
    evidence = next(ROOT.rglob("KernelEvidence.kt")).read_text()
    panel = next(ROOT.rglob("PrivateKernelPanel.kt")).read_text()
    assert "KernelEvidence.append(noBackupFilesDir" in service
    assert "PrivateTransactionPolicy.accepts(Binder.getCallingUid(), Process.myUid()," in service
    assert "code, reply != null, flags, data.dataSize(), data.hasFileDescriptors()" in service
    assert "AtomicFile" in evidence
    assert "const val MAX = 8192" in evidence
    assert "require(validSession(id))" in evidence
    assert "KernelEvidence.read(activity.noBackupFilesDir, id)" in panel
    assert "UUID.randomUUID()" in panel
    assert "Termux integration: UNVERIFIED" in panel


def test_diagnostics_copy_is_user_selected():
    panel = next(ROOT.rglob("PrivateKernelPanel.kt")).read_text()
    assert "setTextIsSelectable(true)" in panel
    assert "copy.setOnClickListener" in panel
    assert "ClipboardManager" not in panel
    assert "setPrimaryClip" not in panel
