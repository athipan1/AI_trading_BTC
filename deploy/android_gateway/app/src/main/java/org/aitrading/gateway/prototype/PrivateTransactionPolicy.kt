package org.aitrading.gateway.prototype

internal object PrivateTransactionPolicy {
    fun accepts(caller: Int, owner: Int, code: Int, hasReply: Boolean,
                flags: Int, size: Int, hasFd: Boolean): Boolean =
        caller == owner && code == 1 && hasReply && flags == 0 && size == 0 && !hasFd
}
