package org.aitrading.gateway.synthetic

import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Fixed synthetic-only wire protocol; new domain separate from the failed Unix transport. */
internal object BinderWire {
    const val descriptor = "org.aitrading.gateway.synthetic.BinderV7"
    const val service = "org.aitrading.gateway.prototype.SyntheticBinderService"
    const val handshake = 1
    const val exchange = 2
    const val requestSize = 57
    const val responseSize = 33
    const val handshakeSize = 48
    const val domain = "BTC-BI7"
    const val lifetimeMs = 90_000L
    const val maxAttempts = 6

    fun hex(bytes: ByteArray): String = bytes.joinToString("") {
        (it.toInt() and 255).toString(16).padStart(2, '0')
    }

    fun mac(key: ByteArray, id: ByteArray, direction: String, body: ByteArray): ByteArray =
        Mac.getInstance("HmacSHA256").run {
            init(SecretKeySpec(key, "HmacSHA256"))
            update("$domain:$direction:".encodeToByteArray())
            update(id)
            doFinal(body)
        }

    fun frame(key: ByteArray, id: ByteArray, counter: Long, nonce: ByteArray, opcode: Byte = 1): ByteArray {
        require(counter > 0 && nonce.size == 16)
        val body = ByteBuffer.allocate(25).putLong(counter).put(nonce).put(opcode).array()
        return body + mac(key, id, "request", body)
    }

    fun verify(key: ByteArray, id: ByteArray, frame: ByteArray, response: ByteArray): Boolean =
        frame.size == requestSize && response.size == responseSize && response[0] == 1.toByte() &&
            MessageDigest.isEqual(response.copyOfRange(1, 33),
                mac(key, id, "response", frame.copyOfRange(0, 25) + response[0]))
}
