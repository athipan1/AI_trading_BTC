package org.aitrading.gateway.prototype

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** No external input. Encrypt a fresh random synthetic canary, never a real credential. */
internal data class VaultReport(val roundTrip: Boolean, val tamperRejected: Boolean, val nonExportable: Boolean)

object CanaryVault {
    private const val alias = "btc-prototype-canary-v1"
    fun selfTest(context: Context): Boolean = evaluate(context).roundTrip

    @Synchronized
    internal fun evaluate(context: Context): VaultReport {
        return try {
            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val key = if (store.containsAlias(alias)) {
                store.getKey(alias, null) as SecretKey
            } else {
                KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
                    init(KeyGenParameterSpec.Builder(alias,
                        KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                        .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                        .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                        .setRandomizedEncryptionRequired(true).build())
                }.generateKey()
            }
            val plain = ByteArray(32).also { SecureRandom().nextBytes(it) }
            try {
                val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                cipher.init(Cipher.ENCRYPT_MODE, key)
                val iv = cipher.iv
                check(iv.size == 12)
                val blob = iv + cipher.doFinal(plain)
                val file = AtomicFile(File(context.noBackupFilesDir, "synthetic-canary.bin"))
                val output = file.startWrite()
                try {
                    output.write(blob)
                    file.finishWrite(output)
                } catch (e: Exception) {
                    file.failWrite(output)
                    throw e
                }
                val stored = file.openRead().use { ByteArray(61).let { buffer ->
                    var count = 0
                    while (count < buffer.size) {
                        val n = it.read(buffer, count, buffer.size - count)
                        if (n <= 0) break
                        count += n
                    }
                    buffer.copyOf(count)
                } }
                check(stored.size == 60)
                cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, stored.copyOfRange(0, 12)))
                val recovered = cipher.doFinal(stored.copyOfRange(12, stored.size))
                val roundTrip = try { recovered.contentEquals(plain) } finally { recovered.fill(0) }
                val exported = key.encoded
                val nonExportable = exported == null
                exported?.fill(0)
                // Mutate only an in-memory copy of the synthetic ciphertext.
                val tampered = stored.copyOfRange(12, stored.size)
                tampered[0] = (tampered[0].toInt() xor 1).toByte()
                cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, stored.copyOfRange(0, 12)))
                val tamperRejected = try {
                    cipher.doFinal(tampered).fill(0)
                    false
                } catch (_: AEADBadTagException) { true } finally { tampered.fill(0) }
                VaultReport(roundTrip, tamperRejected, nonExportable)
            } finally { plain.fill(0) }
        } catch (_: Exception) { VaultReport(false, false, false) }
    }
}
