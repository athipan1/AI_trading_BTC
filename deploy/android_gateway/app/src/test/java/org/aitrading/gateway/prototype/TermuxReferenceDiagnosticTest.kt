package org.aitrading.gateway.prototype

import org.junit.Assert.assertEquals
import org.junit.Test

class TermuxReferenceDiagnosticTest {
    @Test fun observedFingerprintIsNotTrusted() {
        assertEquals("OBSERVED_MATCH (NOT TRUSTED)", TermuxDiagnosticPolicy.referenceComparison(
            "738f0a30a04d3c8a1be304af18d0779bcf3ea88fb60808f657a3521861c2ebf9"))
    }

    @Test fun unknownFingerprintIsNotTrusted() {
        for (value in listOf("", "0".repeat(64), "invalid")) {
            assertEquals("NO_MATCH (NOT TRUSTED)", TermuxDiagnosticPolicy.referenceComparison(value))
        }
    }
}
