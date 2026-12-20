package org.aitrading.gateway.prototype

internal object BinderTransactionPolicy {
    // Binder may supply internal flags even for synchronous calls.
    // Only the one-way bit determines whether a reply is expected.
    fun isSynchronous(flags: Int): Boolean = (flags and 1) == 0
}
