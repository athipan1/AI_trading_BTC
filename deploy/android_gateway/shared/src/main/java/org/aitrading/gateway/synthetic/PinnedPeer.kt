package org.aitrading.gateway.synthetic

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import java.security.MessageDigest

internal data class PinnedPeer(val name: String, val uid: Int, val certificate: String) {
    fun matches(context: Context, caller: Int): Boolean =
        caller == uid && resolve(context, name) == this

    companion object {
        const val gateway = "org.aitrading.gateway.prototype"
        const val probe = "org.aitrading.gateway.securityprobe"

        @Suppress("DEPRECATION")
        fun resolve(context: Context, name: String): PinnedPeer? = try {
            require(name == gateway || name == probe)
            val pm = context.packageManager
            val info = pm.getPackageInfo(name, if (Build.VERSION.SDK_INT >= 28)
                PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES)
            val uid = requireNotNull(info.applicationInfo).uid
            val signers = if (Build.VERSION.SDK_INT >= 28)
                info.signingInfo?.apkContentsSigners else info.signatures
            require(uid > 0 && pm.getPackagesForUid(uid)?.toSet() == setOf(name))
            val certificate = requireNotNull(signers).single().toByteArray()
            PinnedPeer(name, uid, BinderWire.hex(MessageDigest.getInstance("SHA-256").digest(certificate)))
        } catch (_: Exception) { null }
    }
}
