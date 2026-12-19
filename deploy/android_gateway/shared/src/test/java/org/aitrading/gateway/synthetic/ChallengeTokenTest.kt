package org.aitrading.gateway.synthetic

import org.junit.Assert.*
import org.junit.Test

class ChallengeTokenTest {
    @Test fun exactRoleAndLength() {
        val blob = ByteArray(60) { it.toByte() }
        val token = ChallengeToken.encode(Role.GATEWAY, blob)
        assertEquals(130, token.length)
        assertArrayEquals(blob, ChallengeToken.decode(token, Role.GATEWAY))
        assertNull(ChallengeToken.decode(token, Role.PROBE))
        assertNull(ChallengeToken.decode(token + "0", Role.GATEWAY))
        assertNull(ChallengeToken.decode(token.dropLast(1), Role.GATEWAY))
        assertNull(ChallengeToken.decode(token.replaceRange(10, 11, "z"), Role.GATEWAY))
        assertNull(ChallengeToken.decode(" " + token, Role.GATEWAY))
        assertNull(ChallengeToken.decode("api-key-not-a-challenge", Role.GATEWAY))
    }

    @Test fun pasteOnlyPeerToken() {
        val token = ChallengeToken.encode(Role.PROBE, ByteArray(60))
        assertTrue(ChallengeToken.acceptsInput(token, Role.PROBE))
        assertTrue(ChallengeToken.acceptsInput("", Role.PROBE))
        assertFalse(ChallengeToken.acceptsInput(token, Role.GATEWAY))
        assertFalse(ChallengeToken.acceptsInput(token.dropLast(1), Role.PROBE))
        assertFalse(ChallengeToken.acceptsInput("not-a-synthetic-token", Role.PROBE))
    }

    @Test fun fingerprintAndRoleBinding() {
        val blob = ByteArray(60)
        val a = ChallengeToken.encode(Role.GATEWAY, blob)
        val b = ChallengeToken.encode(Role.PROBE, blob)
        assertEquals(64, ChallengeToken.fingerprint(a).length)
        assertEquals(ChallengeToken.fingerprint(a), ChallengeToken.fingerprint(a))
        assertNotEquals(ChallengeToken.fingerprint(a), ChallengeToken.fingerprint(b))
        assertNotEquals(ChallengeToken.aad(Role.GATEWAY).toList(), ChallengeToken.aad(Role.PROBE).toList())
        assertNotEquals(Role.GATEWAY.ownerAlias, Role.PROBE.ownerAlias)
    }
}
