package org.aitrading.gateway.prototype

import android.app.Service
import android.content.Intent
import android.os.Binder
import android.os.IBinder
import android.os.Parcel
import android.os.Process

/** Private diagnostic only. No external caller is authorized in B.2. */
class TermuxDiagnosticService : Service() {
    private val endpoint = object : Binder() {
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (Binder.getCallingUid() != Process.myUid()) return false
            if (code != IBinder.FIRST_CALL_TRANSACTION || reply == null ||
                flags != 0 || data.dataSize() != 0 || data.hasFileDescriptors()) return false
            reply.writeNoException()
            reply.writeString(TermuxIdentityDiagnostic.report(applicationContext))
            return true
        }
    }

    override fun onBind(intent: Intent?): IBinder = endpoint
}
