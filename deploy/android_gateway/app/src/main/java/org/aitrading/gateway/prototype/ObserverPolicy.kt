package org.aitrading.gateway.prototype

/** Synthetic protocol only. No broker, socket, signer or exchange credentials. */
object ObserverPolicy {
    private val request = """{"operation":"exposure"}""".encodeToByteArray()
    private val paths = setOf(
        "/fapi/v3/positionRisk", "/fapi/v1/openOrders", "/fapi/v1/openAlgoOrders"
    )
    fun accepts(raw: ByteArray): Boolean = raw.size <= 256 && raw.contentEquals(request)
    fun allows(method: String, path: String): Boolean = method == "GET" && path in paths
    fun dispatch(raw: ByteArray): String {
        val reason = if (accepts(raw)) "SYNTHETIC_ONLY" else "OPERATION_DENIED"
        return """{"stage":"BLOCKED","reason":"$reason","credential_containment_verified":false,"external_fence_verified":false,"observer_read_only_verified":false,"independent_uid_verified":false,"deployment_authorized":false,"full_hermes_authorized":false,"submit_authorized":false,"restart_authorized":false,"stop_authorized":false,"handoff_authorized":false,"order_sent":false,"signal_sent":false}"""
    }
}
