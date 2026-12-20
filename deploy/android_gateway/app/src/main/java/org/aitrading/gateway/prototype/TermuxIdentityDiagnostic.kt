package org.aitrading.gateway.prototype

import android.content.Context
import android.content.pm.PackageManager
import android.content.pm.Signature
import android.os.Build
import java.security.MessageDigest

internal object TermuxIdentityDiagnostic {
    const val packageName = "com.termux"

    private fun digest(signature: Signature): String =
        MessageDigest.getInstance("SHA-256").digest(signature.toByteArray())
            .joinToString("") { "%02x".format(it.toInt() and 255) }

    private fun safeLabel(value: String?): String =
        value?.take(160)?.map { if (it.isLetterOrDigit() || it in "._-") it else '?' }
            ?.joinToString("") ?: "UNKNOWN"

    @Suppress("DEPRECATION")
    fun report(context: Context): String {
        val blocked = "\nTransport feasibility: UNVERIFIED\nPublisher trust: UNVERIFIED\nBinder identity: UNVERIFIED\nDeployment: BLOCKED"
        if (Build.VERSION.SDK_INT < 28) return "Termux package: UNSUPPORTED" + blocked
        return try {
            val pm = context.packageManager
            val info = pm.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
            val uid = info.applicationInfo?.uid ?: return "Termux package: UNVERIFIED" + blocked
            val signing = info.signingInfo
            val signers = signing?.apkContentsSigners
            val packages = pm.getPackagesForUid(uid)
            val shared = info.sharedUserId != null
            if (!TermuxDiagnosticPolicy.candidate(uid, packages?.toList(), signers?.size ?: 0,
                    shared)) return "Termux package: AMBIGUOUS" + blocked
            val current = digest(signers!!.single())
            val history = signing?.signingCertificateHistory?.map(::digest)
            val installer = try {
                if (Build.VERSION.SDK_INT >= 30) {
                    val source = pm.getInstallSourceInfo(packageName)
                    "Installing package: ${safeLabel(source.installingPackageName)}\n" +
                        "Initiating package: ${safeLabel(source.initiatingPackageName)}"
                } else {
                    "Installing package: ${safeLabel(pm.getInstallerPackageName(packageName))}"
                }
            } catch (_: Exception) {
                "Installing package: UNKNOWN"
            }
            "Termux package: CANDIDATE\nUID: $uid\n" +
                "Version name: ${safeLabel(info.versionName)}\nVersion code: ${info.longVersionCode}\n" +
                "Package mapping: com.termux\nShared UID: $shared\n$installer\n" +
                "Current certificate SHA-256: $current\n" +
                "Signing history SHA-256: ${history?.joinToString(", ") ?: "UNKNOWN"}\n" +
                "Upstream reference: ${PublisherReference.classify(current)}\n" +
                "Reference comparison: ${TermuxDiagnosticPolicy.referenceComparison(current)}" + blocked
        } catch (_: Exception) {
            "Termux package: UNVERIFIED" + blocked
        }
    }
}
