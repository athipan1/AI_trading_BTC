package org.aitrading.gateway.prototype

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PrivateTransactionPolicyTest {
    @Test fun rejectsEachInvalidFieldAndRecovers() {
        fun valid() = PrivateTransactionPolicy.accepts(10453, 10453, 1, true, 0, 0, false)
        assertTrue(valid())
        assertFalse(PrivateTransactionPolicy.accepts(10454, 10453, 1, true, 0, 0, false))
        assertFalse(PrivateTransactionPolicy.accepts(10453, 10453, 2, true, 0, 0, false))
        assertFalse(PrivateTransactionPolicy.accepts(10453, 10453, 1, false, 0, 0, false))
        assertFalse(PrivateTransactionPolicy.accepts(10453, 10453, 1, true, 1, 0, false))
        assertFalse(PrivateTransactionPolicy.accepts(10453, 10453, 1, true, 0, 4, false))
        assertFalse(PrivateTransactionPolicy.accepts(10453, 10453, 1, true, 0, 0, true))
        assertTrue(valid())
    }
}
