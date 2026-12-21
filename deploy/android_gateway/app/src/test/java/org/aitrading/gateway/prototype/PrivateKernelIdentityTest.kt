package org.aitrading.gateway.prototype

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PrivateKernelIdentityTest {
    @Test fun identityRequiresBothUidsAndDistinctPositivePid() {
        assertTrue(PrivateKernelIdentity.matches("SYNTHETIC_KERNEL:10453:123:10453:456", 10453, 123))
        for (value in listOf(null, "", "SYNTHETIC_KERNEL:10454:123:10453:456",
            "SYNTHETIC_KERNEL:10453:124:10453:456", "SYNTHETIC_KERNEL:10453:123:10454:456",
            "SYNTHETIC_KERNEL:10453:123:10453:123", "SYNTHETIC_KERNEL:10453:123:10453:0",
            "SYNTHETIC_KERNEL:10453:123:10453:-1", "SYNTHETIC_KERNEL:10453:123:10453:x",
            "SYNTHETIC_KERNEL:10453:123:10453:456:extra")) {
            assertFalse(PrivateKernelIdentity.matches(value, 10453, 123))
        }
    }
    @Test fun timeoutDoesNotReleaseWorker() {
        val lease = PrivateKernelLease()
        assertTrue(lease.acquire())
        assertFalse(lease.acquire())
        assertTrue(lease.startWorker())
        assertFalse(lease.startWorker())
        lease.finishSession()
        assertFalse(lease.acquire())
        lease.finishWorker()
        assertTrue(lease.acquire())
        lease.finishSession()
        assertTrue(lease.acquire())
    }
    @Test fun finishedSessionCannotStartWorker() {
        val lease = PrivateKernelLease()
        assertTrue(lease.acquire())
        assertTrue(lease.startWorker())
        lease.finishSession()
        assertFalse(lease.startWorker())
        assertFalse(lease.acquire())
        lease.finishWorker()
        assertTrue(lease.acquire())
    }
    @Test fun workerCompletionDoesNotReleaseLiveSession() {
        val lease = PrivateKernelLease()
        assertTrue(lease.acquire())
        assertTrue(lease.startWorker())
        lease.finishWorker()
        assertFalse(lease.acquire())
        lease.finishSession()
        assertTrue(lease.acquire())
    }
}
