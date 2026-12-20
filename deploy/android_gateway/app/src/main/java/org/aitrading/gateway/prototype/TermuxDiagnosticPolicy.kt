package org.aitrading.gateway.prototype

internal object TermuxDiagnosticPolicy {
    fun candidate(uid: Int, packages: List<String>?, signers: Int, shared: Boolean): Boolean =
        uid >= 0 && uid % 100000 in 10000..19999 &&
            packages == listOf("com.termux") && signers == 1 && !shared
}
