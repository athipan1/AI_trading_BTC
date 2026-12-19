package org.aitrading.gateway.synthetic

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal data class LocalEvidence(
    val ownerRoundTrip: Boolean,
    val sharedRoundTrip: Boolean,
    val peerAlias: String,
    val token: String?
)

internal data class PeerEvidence(val result: String, val fingerprint: String?)

/** Only dedicated synthetic aliases. Never look up the existing Gateway vault or actual credentials. */
internal object KeystoreChallenge {
    private const val sharedAlias = "btc-synthetic-same-alias-v5"

    private fun store(): KeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun localKey(store: KeyStore, alias: String): SecretKey {
        if (store.containsAlias(alias)) return store.getKey(alias, null) as SecretKey
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build())
        }.generateKey()
    }

    private fun nonExportable(key: SecretKey): Boolean {
        val bytes = key.encoded
        return try { bytes == null } finally { bytes?.fill(0) }
    }

    private fun decrypt(key: SecretKey, role: Role, blob: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob.copyOfRange(0, 12)))
        cipher.updateAAD(ChallengeToken.aad(role))
        return cipher.doFinal(blob.copyOfRange(12, blob.size))
    }

    private fun roundTrip(key: SecretKey, role: Role): ByteArray? {
        val plain = ByteArray(32).also { SecureRandom().nextBytes(it) }
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, key)
            cipher.updateAAD(ChallengeToken.aad(role))
            check(cipher.iv.size == 12)
            val blob = cipher.iv + cipher.doFinal(plain)
            val recovered = decrypt(key, role, blob)
            val ok = try { recovered.contentEquals(plain) } finally { recovered.fill(0) }
            return if (ok && nonExportable(key)) blob else null
        } finally { plain.fill(0) }
    }

    @Synchronized
    fun prepare(role: Role): LocalEvidence = try {
        val store = store()
        val owner = roundTrip(localKey(store, role.ownerAlias), role) != null
        val shared = roundTrip(localKey(store, sharedAlias), role)
        // Never create, replace, delete, or use the peer's exclusive alias.
        val peerAlias = if (!store.containsAlias(role.peer.ownerAlias) &&
            store.getKey(role.peer.ownerAlias, null) == null) "NOT_VISIBLE" else "VISIBLE_UNEXPECTED"
        val token = if (owner && shared != null && peerAlias == "NOT_VISIBLE") {
            ChallengeToken.encode(role, shared)
        } else null
        LocalEvidence(owner, shared != null, peerAlias, token)
    } catch (_: Exception) {
        LocalEvidence(false, false, "UNVERIFIED", null)
    }

    @Synchronized
    fun verifyPeer(role: Role, token: String): PeerEvidence {
        val blob = ChallengeToken.decode(token, role.peer) ?: return PeerEvidence("INVALID_TOKEN", null)
        val fingerprint = ChallengeToken.fingerprint(token)
        return try {
            val store = store()
            // Read existing local synthetic key only; never create keys on verify.
            val key = store.getKey(sharedAlias, null) as? SecretKey
                ?: return PeerEvidence("UNVERIFIED", fingerprint)
            val owner = store.getKey(role.ownerAlias, null) as? SecretKey
                ?: return PeerEvidence("UNVERIFIED", fingerprint)
            if (store.containsAlias(role.peer.ownerAlias) ||
                store.getKey(role.peer.ownerAlias, null) != null) {
                return PeerEvidence("VISIBLE_UNEXPECTED", fingerprint)
            }
            if (roundTrip(owner, role) == null || roundTrip(key, role) == null) {
                return PeerEvidence("UNVERIFIED", fingerprint)
            }
            val result = try {
                decrypt(key, role.peer, blob).fill(0)
                "DECRYPTED_UNEXPECTED"
            } catch (_: AEADBadTagException) {
                "AUTH_TAG_REJECTED"
            }
            PeerEvidence(result, fingerprint)
        } catch (_: Exception) {
            PeerEvidence("UNVERIFIED", fingerprint)
        } finally { blob.fill(0) }
    }
}
