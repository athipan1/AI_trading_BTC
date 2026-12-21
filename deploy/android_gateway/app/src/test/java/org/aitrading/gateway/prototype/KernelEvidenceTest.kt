package org.aitrading.gateway.prototype
import org.junit.Assert.*
import org.junit.Test

class KernelEvidenceTest {
    @Test fun sessionValidation() {
        assertTrue(KernelEvidence.validSession("12345678-1234-1234-1234-123456789abc"))
        assertFalse(KernelEvidence.validSession("../escape"))
        assertFalse(KernelEvidence.validSession("1-1-1-1-1"))
    }
    @Test fun actionScope() {
        val id = "12345678-1234-1234-1234-123456789abc"
        assertEquals(id, KernelEvidence.sessionFromAction(KernelEvidence.ACTION_PREFIX + id))
        assertNull(KernelEvidence.sessionFromAction(id))
        assertNull(KernelEvidence.sessionFromAction(KernelEvidence.ACTION_PREFIX + "../escape"))
        assertNull(KernelEvidence.sessionFromAction("org.aitrading.gateway.prototype.PRIVATE_DEATH_TEST"))
    }
    @Test fun reasonsAgreeWithPolicy() {
        for (uid in listOf(1,2)) for (code in listOf(1,2))
        for (reply in listOf(true,false)) for (flags in listOf(0,1,16))
        for (size in listOf(0,4)) for (fd in listOf(true,false)) {
            assertEquals(PrivateTransactionPolicy.accepts(uid,1,code,reply,flags,size,fd),
                KernelEvidence.reasons(uid,1,code,reply,flags,size,fd) == "NONE")
        }
    }
}
