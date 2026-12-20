package org.aitrading.gateway.prototype

import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Fixed-size synthetic request and response. No exchange input or output. */
internal class LocalTransportSession(
    private val sessionId: ByteArray,
    secret: ByteArray,
    private val clock: () -> Long,
    private val expectedUid: Int,
    private val domain: String = "BTC-LS6"
) {
    private val key = secret.copyOf()
    private val started = clock()
    private var lastCounter = 0L
    private var closed = false
    var attempts = 0
        private set
    var accepted = 0
        private set
    var lastReason = "READY"
        private set

    init { require(sessionId.size == 16 && key.size == 32 && expectedUid > 0) }

    companion object {
        const val lifetimeMs = 90_000L
        const val maxAttempts = 6
        const val requestSize = 57
        const val responseSize = 33
        private val operation = """{"operation":"exposure"}""".encodeToByteArray()
        fun mac(key: ByteArray, id: ByteArray, direction: String, body: ByteArray, domain: String = "BTC-LS6"): ByteArray =
            Mac.getInstance("HmacSHA256").run {
                init(SecretKeySpec(key, "HmacSHA256"))
                update("$domain:$direction:".encodeToByteArray())
                update(id)
                doFinal(body)
            }
        fun hex(bytes: ByteArray): String = bytes.joinToString("") {
            (it.toInt() and 255).toString(16).padStart(2, '0')
        }
    }

    fun remaining(): Long {
        val elapsed = clock() - started
        return if (closed || elapsed < 0) 0 else (lifetimeMs - elapsed).coerceAtLeast(0)
    }

    fun available(): Boolean = remaining() > 0 && attempts < maxAttempts

    // Every accepted connection consumes one attempt, including wrong UID or incomplete input.
    fun begin(uid: Int): Boolean {
        if (!available()) { lastReason = "SESSION_CLOSED"; return false }
        attempts++
        if (uid != expectedUid) { lastReason = "UID_DENIED"; return false }
        lastReason = "READ_PENDING"
        return true
    }

    fun receive(raw: ByteArray): ByteArray? {
        if (lastReason != "READ_PENDING") return null
        lastReason = "FRAME_DENIED"
        if (remaining() <= 0 || raw.size != requestSize) return null
        val body = raw.copyOfRange(0, 25)
        if (!MessageDigest.isEqual(mac(key, sessionId, "request", body, domain), raw.copyOfRange(25, 57))) {
            lastReason = "MAC_DENIED"
            return null
        }
        val counter = ByteBuffer.wrap(body).long
        if (counter <= lastCounter) { lastReason = "REPLAY_DENIED"; return null }
        lastCounter = counter
        if (body[24] != 1.toByte() || !ObserverPolicy.accepts(operation)) {
            lastReason = "OPERATION_DENIED"
            return null
        }
        if (remaining() <= 0) return null
        val status = byteArrayOf(1)
        val response = status + mac(key, sessionId, "response", body + status, domain)
        accepted++
        lastReason = "SYNTHETIC_ONLY"
        return response
    }

    fun close() { closed = true; key.fill(0) }
}
