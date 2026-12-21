package org.aitrading.gateway.prototype

import android.app.Service
import android.app.Application
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.content.Intent
import android.os.Binder
import android.os.IBinder
import android.os.Parcel
import android.os.Process

/** Private diagnostic only. No external caller is authorized. */
class TermuxDiagnosticService : Service() {
    @Volatile private var evidenceSession: String? = null
    private val endpoint = PrivateDiagnosticEndpoint(report = { "SYNTHETIC_KERNEL:${Binder.getCallingUid()}:${Binder.getCallingPid()}:${Process.myUid()}:${Process.myPid()}" }, evidence = { line ->
        evidenceSession?.let { id -> runCatching { KernelEvidence.append(noBackupFilesDir, id, line) } }
    })
    private val deathHandler = Handler(Looper.getMainLooper())
    private val deathTask = Runnable {
        if (Application.getProcessName() == packageName + ":private_diagnostic") {
            Process.killProcess(Process.myPid())
        }
    }
    override fun onUnbind(intent: Intent?): Boolean {
        evidenceSession = null
        deathHandler.removeCallbacks(deathTask)
        return super.onUnbind(intent)
    }
    override fun onDestroy() {
        deathHandler.removeCallbacks(deathTask)
        super.onDestroy()
    }
    override fun onBind(intent: Intent?): IBinder {
        evidenceSession = intent?.getStringExtra(KernelEvidence.EXTRA)?.takeIf(KernelEvidence::validSession)
        // Separate explicit owner-only bind action, never a transaction command.
        if (intent?.action == DEATH_TEST && Build.VERSION.SDK_INT >= 28 &&
            Application.getProcessName() == packageName + ":private_diagnostic") {
            deathHandler.removeCallbacks(deathTask)
            deathHandler.postDelayed(deathTask, 3000)
        }
        return endpoint
    }

    companion object {
        internal const val DEATH_TEST = "org.aitrading.gateway.prototype.PRIVATE_DEATH_TEST"
    }
}

internal class PrivateDiagnosticEndpoint(private val evidence: (String) -> Unit = {}, private val report: () -> String) : Binder() {
    public override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
        android.util.Log.i("PrivateKernelIPC", "code=$code flags=$flags size=${data.dataSize()} fd=${data.hasFileDescriptors()} reply=${reply != null} callerUid=${Binder.getCallingUid()} callerPid=${Binder.getCallingPid()} ownerUid=${Process.myUid()} servicePid=${Process.myPid()}")
        val reason = KernelEvidence.reasons(Binder.getCallingUid(), Process.myUid(), code, reply != null, flags, data.dataSize(), data.hasFileDescriptors())
        runCatching { evidence("code=$code flags=$flags size=${data.dataSize()} fd=${data.hasFileDescriptors()} reply=${reply != null} callerUid=${Binder.getCallingUid()} callerPid=${Binder.getCallingPid()} ownerUid=${Process.myUid()} servicePid=${Process.myPid()} rejection=$reason") }
        if (!PrivateTransactionPolicy.accepts(Binder.getCallingUid(), Process.myUid(),
                code, reply != null, flags, data.dataSize(), data.hasFileDescriptors())) return false
        val output = requireNotNull(reply)
        output.writeNoException()
        output.writeString(report())
        return true
    }
}
