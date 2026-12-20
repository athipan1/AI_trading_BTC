package org.aitrading.gateway.prototype

import org.junit.Test
import org.junit.Assert.*

class BinderLifecycleTest {
    private val uid = 10454
    private val id = ByteArray(16) { 1 }
    private val key = ByteArray(32) { 2 }
    private var now = 100L
    private fun session() = LocalTransportSession(id.copyOf(), key, { now }, uid, "BTC-BI7")

    @Test fun expiryBoundary() {
        val s = session()
        now += 89999
        assertTrue(s.available())
        now++
        assertFalse(s.available())
        assertFalse(s.begin(uid))
    }

    @Test fun revokedPendingRequestCannotComplete() {
        val s = session()
        assertTrue(s.begin(uid))
        s.close()
        assertNull(s.receive(ByteArray(57)))
        assertFalse(s.begin(uid))
        s.close()
        assertEquals(0L, s.remaining())
    }

    @Test fun malformedAttemptsExhaustBudget() {
        val s = session()
        repeat(6) {
            assertTrue(s.begin(uid))
            assertNull(s.receive(byteArrayOf()))
        }
        assertEquals(6, s.attempts)
        assertFalse(s.available())
        assertFalse(s.begin(uid))
    }

    @Test fun newSessionDoesNotReviveRevokedSession() {
        val old = session()
        old.close()
        val fresh = session()
        assertTrue(fresh.begin(uid))
        assertFalse(old.begin(uid))
    }

    @Test fun clockRollbackFailsClosed() {
        val s = session()
        now--
        assertFalse(s.available())
    }
}
