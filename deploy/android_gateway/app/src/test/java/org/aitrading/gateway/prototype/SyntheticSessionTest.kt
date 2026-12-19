package org.aitrading.gateway.prototype

import org.junit.Assert.*
import org.junit.Test

class SyntheticSessionTest {
    private val exposure = """{"operation":"exposure"}""".encodeToByteArray()
    private fun accepted(result: String) = result.contains("\"reason\":\"SYNTHETIC_ONLY\"")

    @Test fun authenticationAndReplay() {
        val session = SyntheticSession()
        val other = SyntheticSession()
        try {
            val frame = session.syntheticFrame(1, exposure)
            assertFalse(accepted(other.receive(frame)))
            val tampered = frame.copyOf().apply { this[8] = 0 }
            assertFalse(accepted(session.receive(tampered)))
            assertTrue(accepted(session.receive(frame)))
            assertFalse(accepted(session.receive(frame)))
            assertTrue(accepted(session.receive(session.syntheticFrame(2, exposure))))
        } finally { session.close(); other.close() }
    }

    @Test fun operationAndSizeBounds() {
        val session = SyntheticSession()
        try {
            assertFalse(accepted(session.receive(ByteArray(297))))
            assertFalse(accepted(session.receive(session.syntheticFrame(1, """{"operation":"submit"}""".encodeToByteArray()))))
            assertFalse(accepted(session.receive(session.syntheticFrame(1, exposure))))
            val result = session.receive(session.syntheticFrame(2, exposure))
            assertTrue(accepted(result))
            assertTrue(result.contains("\"deployment_authorized\":false"))
            assertTrue(result.contains("\"order_sent\":false"))
        } finally { session.close() }
    }

    @Test fun rateAndExpiry() {
        var now = 0L
        val session = SyntheticSession { now }
        try {
            repeat(6) { assertFalse(accepted(session.receive(byteArrayOf()))) }
            assertFalse(accepted(session.receive(session.syntheticFrame(1, exposure))))
        } finally { session.close() }
        val fresh = SyntheticSession { now }
        val frame = fresh.syntheticFrame(1, exposure)
        now = 15_000
        assertFalse(accepted(fresh.receive(frame)))
        now = 0
        assertFalse(accepted(fresh.receive(frame)))
    }

    @Test fun selfTestAndClosedSession() {
        assertTrue(SyntheticSession.selfTest())
        val session = SyntheticSession()
        val frame = session.syntheticFrame(1, exposure)
        session.close()
        assertFalse(accepted(session.receive(frame)))
    }
}
