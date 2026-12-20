package org.aitrading.gateway.prototype

import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer

class LocalTransportSessionTest {
    private val id = ByteArray(16) { it.toByte() }
    private val key = ByteArray(32) { it.toByte() }
    private var now = 0L
    private val uid = 10400
    private fun session() = LocalTransportSession(id, key, { now }, uid)
    private fun frame(counter: Long, op: Byte = 1): ByteArray {
        val body = ByteBuffer.allocate(25).putLong(counter)
            .put(ByteArray(16) { (it + 16).toByte() }).put(op).array()
        return body + LocalTransportSession.mac(key, id, "request", body)
    }

    @Test fun crossLanguageKnownAnswer() {
        val s = session()
        val raw = frame(1)
        assertEquals("0000000000000001101112131415161718191a1b1c1d1e1f012fd57f279ac2126395a4a3d8f743c2de0dc383629e8ed00dffa2d58ffca95f13", LocalTransportSession.hex(raw))
        assertTrue(s.begin(uid))
        assertEquals("01f5ba66aaf81224e831a66949963cacb536742c24e3a7669992475406f6d126dc",
            LocalTransportSession.hex(requireNotNull(s.receive(raw))))
        assertNull(s.receive(raw))
        s.close()
    }

    @Test fun uidReplayTamperOperationAndRate() {
        val s = session()
        assertFalse(s.begin(uid + 1))
        assertEquals("UID_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        assertNotNull(s.receive(frame(1)))
        assertTrue(s.begin(uid))
        assertNull(s.receive(frame(1)))
        assertEquals("REPLAY_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        val corrupt = frame(2)
        corrupt[56] = (corrupt[56].toInt() xor 1).toByte()
        assertNull(s.receive(corrupt))
        assertEquals("MAC_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        assertNull(s.receive(frame(2, 2)))
        assertEquals("OPERATION_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        assertNotNull(s.receive(frame(3)))
        assertFalse(s.begin(uid))
        assertEquals(6, s.attempts)
        assertEquals(2, s.accepted)
        s.close()
        assertFalse(s.available())
    }

    @Test fun expiryAndMalformedFrame() {
        val s = session()
        assertTrue(s.begin(uid))
        assertNull(s.receive(ByteArray(58)))
        assertEquals("FRAME_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        now = 90_000
        assertNull(s.receive(frame(1)))
        assertFalse(s.begin(uid))
        s.close()
    }
}
