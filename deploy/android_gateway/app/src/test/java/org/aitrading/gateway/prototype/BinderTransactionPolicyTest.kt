package org.aitrading.gateway.prototype

import org.junit.Assert.*
import org.junit.Test

class BinderTransactionPolicyTest {
    @Test fun synchronousFlags() {
        for (flags in listOf(0, 0x10, 0x100, 0x110)) {
            assertTrue(BinderTransactionPolicy.isSynchronous(flags))
        }
    }
    @Test fun oneWayAlwaysDenied() {
        for (flags in listOf(1, 0x11, 0x101, 0x111, -1)) {
            assertFalse(BinderTransactionPolicy.isSynchronous(flags))
        }
    }
}
