package org.aitrading.gateway.prototype

import java.security.MessageDigest
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** In-memory synthetic session. No external transport or credential access. */
internal class SyntheticSession(private val clock: () -> Long = { System.nanoTime() / 1_000_000 }) {
    private val key = ByteArray(32).also { SecureRandom().nextBytes(it) }
    private val started = clock()
    private var sequence = 0L
    private var window = started
    private var attempts = 0
    private var closed = false

    // Fixed-width sequence followed by exact operation bytes; domain separated MAC.
    private fun tag(frame: ByteArray): ByteArray = Mac.getInstance("HmacSHA256").run {
        init(SecretKeySpec(key, "HmacSHA256"))
        update("BTC-SYNTHETIC-V1:request:".encodeToByteArray())
        doFinal(frame)
    }

    @Synchronized
    fun syntheticFrame(counter: Long, operation: ByteArray): ByteArray {
        require(!closed && operation.size <= 256 && counter > 0)
        val frame = java.nio.ByteBuffer.allocate(8 + operation.size).putLong(counter).put(operation).array()
        return frame + tag(frame)
    }

    @Synchronized
    fun receive(raw: ByteArray): String {
        val denied = ObserverPolicy.dispatch(byteArrayOf())
        if (closed) return denied
        return try {
            val now = clock()
            if (now < window || now - started >= 15_000) {
                close()
                return denied
            }
            // Session lifetime is shorter than the rate window; six attempts total.
            if (attempts >= 6) return denied
            attempts++
            if (raw.size !in 41..296) return denied
            val frame = raw.copyOfRange(0, raw.size - 32)
            if (!MessageDigest.isEqual(tag(frame), raw.copyOfRange(raw.size - 32, raw.size))) return denied
            val counter = java.nio.ByteBuffer.wrap(frame).long
            if (counter <= sequence || counter <= 0) return denied
            sequence = counter
            val operation = frame.copyOfRange(8, frame.size)
            if (!ObserverPolicy.accepts(operation)) return denied
            if (clock() - started >= 15_000) {
                close()
                return denied
            }
            ObserverPolicy.dispatch(operation)
        } catch (_: Exception) {
            close()
            denied
        }
    }

    @Synchronized
    fun close() {
        closed = true
        key.fill(0)
    }

    companion object {
        fun selfTest(): Boolean = try {
            val session = SyntheticSession()
            try {
                val frame = session.syntheticFrame(1, """{"operation":"exposure"}""".encodeToByteArray())
                session.receive(frame).contains("\"reason\":\"SYNTHETIC_ONLY\"") &&
                    session.receive(frame).contains("\"reason\":\"OPERATION_DENIED\"")
            } finally { session.close() }
        } catch (_: Exception) { false }
    }
}
