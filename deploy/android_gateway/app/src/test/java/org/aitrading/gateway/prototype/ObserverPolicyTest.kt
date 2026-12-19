package org.aitrading.gateway.prototype

import org.junit.Assert.*
import org.junit.Test

class ObserverPolicyTest {
    @Test fun exactProtocol() {
        assertTrue(ObserverPolicy.accepts("""{"operation":"exposure"}""".encodeToByteArray()))
        for (raw in listOf("", "{}", """{"operation":"submit"}""",
            """{"operation":"exposure","operation":"submit"}""",
            """{"operation":"exposure","url":"https://example.com"}""",
            """{"operation":"exposure"} """ , "x".repeat(257))) {
            assertFalse(ObserverPolicy.accepts(raw.encodeToByteArray()))
        }
    }
    @Test fun methodAndPath() {
        for (path in listOf("/fapi/v3/positionRisk", "/fapi/v1/openOrders", "/fapi/v1/openAlgoOrders")) {
            assertTrue(ObserverPolicy.allows("GET", path))
            assertFalse(ObserverPolicy.allows("POST", path))
            assertFalse(ObserverPolicy.allows("DELETE", path))
            assertFalse(ObserverPolicy.allows("GET", "$path?symbol=BTCUSDT"))
        }
        assertFalse(ObserverPolicy.allows("GET", "/fapi/v1/order"))
        assertFalse(ObserverPolicy.allows("GET", "https://example.com/fapi/v1/openOrders"))
    }
    @Test fun neverAuthorizes() {
        for (raw in listOf("""{"operation":"exposure"}""", "{}")) {
            val report = ObserverPolicy.dispatch(raw.encodeToByteArray())
            assertTrue(report.contains("\"stage\":\"BLOCKED\""))
            assertFalse(report.contains(":true"))
            assertTrue(report.contains("\"order_sent\":false"))
        }
    }
}
