package org.aitrading.gateway.prototype

import android.app.Service
import android.content.Intent
import android.os.Binder
import android.os.IBinder
import android.os.Parcel
import android.os.Process

/** Private diagnostic only. No external caller is authorized. */
class TermuxDiagnosticService : Service() {
    private val endpoint = PrivateDiagnosticEndpoint { "SYNTHETIC_KERNEL:${Binder.getCallingUid()}:${Binder.getCallingPid()}:${Process.myUid()}:${Process.myPid()}" }
    override fun onBind(intent: Intent?): IBinder = endpoint
}

internal class PrivateDiagnosticEndpoint(private val report: () -> String) : Binder() {
    public override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
        if (!PrivateTransactionPolicy.accepts(Binder.getCallingUid(), Process.myUid(),
                code, reply != null, flags, data.dataSize(), data.hasFileDescriptors())) return false
        val output = requireNotNull(reply)
        output.writeNoException()
        output.writeString(report())
        return true
    }
}
