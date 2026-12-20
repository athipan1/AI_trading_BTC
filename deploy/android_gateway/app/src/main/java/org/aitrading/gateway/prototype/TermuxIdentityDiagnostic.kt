package org.aitrading.gateway.prototype

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import java.security.MessageDigest

internal object TermuxIdentityDiagnostic {
    const val packageName = "com.termux"

    fun report(context: Context): String {
        val blocked = "\nBinder identity: UNVERIFIED\nDeployment: BLOCKED"
        if (Build.VERSION.SDK_INT < 28) return "Termux package: UNSUPPORTED" + blocked
        return try {
            val pm = context.packageManager
            @Suppress("DEPRECATION")
            val info = pm.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
            val uid = info.applicationInfo?.uid ?: return "Termux package: UNVERIFIED" + blocked
            val signers = info.signingInfo?.apkContentsSigners
            val packages = pm.getPackagesForUid(uid)
            if (!TermuxDiagnosticPolicy.candidate(uid, packages?.toList(), signers?.size ?: 0,
                    info.sharedUserId != null)) return "Termux package: AMBIGUOUS" + blocked
            val digest = MessageDigest.getInstance("SHA-256").digest(signers!!.single().toByteArray())
                .joinToString("") { "%02x".format(it.toInt() and 255) }
            "Termux package: CANDIDATE\nUID: $uid\nCurrent certificate SHA-256: $digest" + blocked
        } catch (_: Exception) {
            "Termux package: UNVERIFIED" + blocked
        }
    }
}
