package org.aitrading.gateway.synthetic

import java.security.MessageDigest

internal enum class Role(val code: String, val ownerAlias: String) {
    GATEWAY("G", "btc-synthetic-owner-gateway-v5"),
    PROBE("P", "btc-synthetic-owner-probe-v5");

    val peer: Role get() = if (this == GATEWAY) PROBE else GATEWAY
}

internal object ChallengeToken {
    const val prefix = "BTC-KS5"
    const val blobSize = 60
    const val tokenSize = 130

    fun hex(bytes: ByteArray): String = bytes.joinToString("") {
        (it.toInt() and 255).toString(16).padStart(2, '0')
    }

    fun aad(role: Role): ByteArray = "$prefix:${role.code}".toByteArray(Charsets.US_ASCII)

    fun encode(role: Role, blob: ByteArray): String {
        require(blob.size == blobSize)
        return "$prefix:${role.code}:${hex(blob)}"
    }

    fun decode(token: String, expected: Role): ByteArray? {
        if (token.length != tokenSize || !token.startsWith("$prefix:${expected.code}:")) return null
        val body = token.substring(10)
        if (!body.matches(Regex("[0-9a-f]{120}"))) return null
        return ByteArray(blobSize) { body.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }

    // Paste-only input: accept a complete peer token or an empty field.
    fun acceptsInput(token: String, expected: Role): Boolean = token.isEmpty() || decode(token, expected) != null

    fun fingerprint(token: String): String = hex(
        MessageDigest.getInstance("SHA-256").digest(token.toByteArray(Charsets.US_ASCII))
    )
}
