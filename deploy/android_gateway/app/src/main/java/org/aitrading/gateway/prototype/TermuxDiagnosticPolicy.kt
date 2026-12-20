package org.aitrading.gateway.prototype

internal object TermuxDiagnosticPolicy {
    fun candidate(uid: Int, packages: List<String>?, signers: Int, shared: Boolean): Boolean =
        uid >= 0 && uid % 100000 in 10000..19999 &&
            packages == listOf("com.termux") && signers == 1 && !shared
    // Observed device fingerprint only; not an independently verified publisher pin.
    fun referenceComparison(digest: String): String =
        if (digest == "738f0a30a04d3c8a1be304af18d0779bcf3ea88fb60808f657a3521861c2ebf9")
            "OBSERVED_MATCH (NOT TRUSTED)" else "NO_MATCH (NOT TRUSTED)"
}
