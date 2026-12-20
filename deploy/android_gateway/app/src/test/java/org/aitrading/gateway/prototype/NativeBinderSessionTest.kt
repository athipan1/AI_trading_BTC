package org.aitrading.gateway.prototype

import org.aitrading.gateway.synthetic.BinderWire
import org.junit.Assert.*
import org.junit.Test

class NativeBinderSessionTest {
    private val id = ByteArray(16) { it.toByte() }
    private val key = ByteArray(32) { it.toByte() }
    private val nonce = ByteArray(16) { (it + 16).toByte() }
    private val uid = 10454
    private var now = 0L

    @Test fun domainSeparatedRoundTripAndReplay() {
        val session = LocalTransportSession(id, key, { now }, uid, BinderWire.domain)
        val request = BinderWire.frame(key, id, 1, nonce)
        assertEquals("0000000000000001101112131415161718191a1b1c1d1e1f01" +
            "4dfc62eb3dbc9130d9d95f28c1efa436ef56230c25106277c860776fb86a300c",
            BinderWire.hex(request))
        assertTrue(session.begin(uid))
        val reply = requireNotNull(session.receive(request))
        assertEquals("0115c48d0a6f4193dec1fd18d06d4c8b8b222a076d3369f6bcb719e641ed0309ca",
            BinderWire.hex(reply))
        assertTrue(BinderWire.verify(key, id, request, reply))
        assertFalse(BinderWire.verify(key, id, BinderWire.frame(key, id, 2, nonce), reply))
        assertTrue(session.begin(uid))
        assertNull(session.receive(request))
        assertEquals("REPLAY_DENIED", session.lastReason)
        val old = LocalTransportSession(id, key, { now }, uid)
        assertTrue(old.begin(uid))
        assertNull(old.receive(request))
        assertEquals("MAC_DENIED", old.lastReason)
        old.close()
        session.close()
    }

    @Test fun denyWrongUidAndMalformedAndExpire() {
        val s = LocalTransportSession(id, key, { now }, uid, BinderWire.domain)
        assertFalse(s.begin(uid + 1))
        assertTrue(s.begin(uid))
        assertNull(s.receive(ByteArray(56)))
        assertEquals("FRAME_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        assertNull(s.receive(BinderWire.frame(key, id, 2, nonce, 2)))
        assertEquals("OPERATION_DENIED", s.lastReason)
        assertTrue(s.begin(uid))
        val raw = BinderWire.frame(key, id, 3, nonce)
        raw[56] = (raw[56].toInt() xor 1).toByte()
        assertNull(s.receive(raw))
        assertEquals("MAC_DENIED", s.lastReason)
        now = BinderWire.lifetimeMs
        assertFalse(s.begin(uid))
        s.close()
    }
}
