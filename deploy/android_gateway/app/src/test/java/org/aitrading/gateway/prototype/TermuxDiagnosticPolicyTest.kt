package org.aitrading.gateway.prototype

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TermuxDiagnosticPolicyTest {
    @Test fun candidateOnly() {
        assertTrue(TermuxDiagnosticPolicy.candidate(10400, listOf("com.termux"), 1, false))
    }
    @Test fun rejectsAmbiguity() {
        assertFalse(TermuxDiagnosticPolicy.candidate(10400, listOf("com.termux"), 1, true))
        assertFalse(TermuxDiagnosticPolicy.candidate(10400, listOf("com.termux", "other"), 1, false))
        assertFalse(TermuxDiagnosticPolicy.candidate(10400, null, 1, false))
        assertFalse(TermuxDiagnosticPolicy.candidate(10400, listOf("com.termux"), 2, false))
        assertFalse(TermuxDiagnosticPolicy.candidate(10400, listOf("com.termux"), 0, false))
        assertFalse(TermuxDiagnosticPolicy.candidate(2000, listOf("com.termux"), 1, false))
        assertFalse(TermuxDiagnosticPolicy.candidate(10454, listOf("probe"), 1, false))
    }
}
