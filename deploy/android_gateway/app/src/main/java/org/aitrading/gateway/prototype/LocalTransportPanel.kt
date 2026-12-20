package org.aitrading.gateway.prototype

import android.app.Activity
import android.net.LocalServerSocket
import android.net.LocalSocket
import android.os.Process
import android.os.SystemClock
import android.system.Os
import android.system.OsConstants
import android.system.StructPollfd
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicBoolean

/** User-started, finite-lived abstract Unix socket. No TCP, service or credential access. */
internal class LocalTransportPanel(private val activity: Activity, parent: LinearLayout) {
    private val status = TextView(activity).apply {
        text = "Local transport: STOPPED\nDeployment: BLOCKED"
        isSaveEnabled = false
    }
    private val pairing = TextView(activity).apply {
        setTextIsSelectable(true)
        isSaveEnabled = false
    }
    private val start = Button(activity).apply { text = "Start 90-second local synthetic session" }
    private val stop = Button(activity).apply { text = "Stop local session"; isEnabled = false }
    private var cancellation: AtomicBoolean? = null

    init {
        listOf(status, pairing, start, stop).forEach { parent.addView(it) }
        start.setOnClickListener { launch() }
        stop.setOnClickListener { close() }
    }

    fun close() {
        cancellation?.set(true)
        pairing.text = ""
        stop.isEnabled = false
    }

    private fun launch() {
        if (cancellation != null) return
        val cancelled = AtomicBoolean(false)
        cancellation = cancelled
        start.isEnabled = false
        stop.isEnabled = true
        status.text = "Local transport: STARTING"
        val id = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val secret = ByteArray(32).also { SecureRandom().nextBytes(it) }
        Thread {
            var session: LocalTransportSession? = null
            val audit = mutableListOf<String>()
            var endReason = "STOPPED"
            fun publish(code: String? = null) {
                val snapshot = "Local transport: RUNNING\n" + audit.joinToString("\n") +
                    "\nDeployment: BLOCKED"
                activity.runOnUiThread {
                    if (!activity.isDestroyed && !cancelled.get()) {
                        status.text = snapshot
                        pairing.text = code ?: ""
                    }
                }
            }
            try {
                @Suppress("DEPRECATION")
                val uid = activity.packageManager.getApplicationInfo("com.termux", 0).uid
                check(uid > 0 && uid != Process.myUid())
                val name = "btc-ls6-" + LocalTransportSession.hex(id)
                LocalServerSocket(name).use { server ->
                    val active = LocalTransportSession(id, secret, SystemClock::elapsedRealtime, uid)
                    session = active
                    val code = "BTC-LS6:" + LocalTransportSession.hex(id) +
                        ":${Process.myUid()}:$uid:" + LocalTransportSession.hex(secret)
                    secret.fill(0)
                    audit.add("Expected Termux UID: $uid")
                    publish(code)
                    while (!cancelled.get() && active.available()) {
                        val poll = StructPollfd().apply {
                            fd = server.fileDescriptor
                            events = OsConstants.POLLIN.toShort()
                        }
                        if (Os.poll(arrayOf(poll), 200) == 0) continue
                        if (cancelled.get() || !active.available()) break
                        if ((poll.revents.toInt() and OsConstants.POLLIN) == 0) {
                            endReason = "POLL_FAILED"; break
                        }
                        server.accept().use { peer ->
                            try {
                                val peerUid = peer.peerCredentials.uid
                                if (active.begin(peerUid)) {
                                    val raw = readFrame(peer, active, cancelled)
                                    val response = if (!cancelled.get()) active.receive(raw ?: byteArrayOf()) else null
                                    if (response != null && !cancelled.get()) {
                                        peer.outputStream.write(response)
                                        peer.outputStream.flush()
                                        audit.add("Attempt ${active.attempts}: SYNTHETIC_ONLY")
                                    } else {
                                        audit.add("Attempt ${active.attempts}: ${active.lastReason}")
                                    }
                                } else {
                                    audit.add("Attempt ${active.attempts}: ${active.lastReason}")
                                }
                            } catch (_: Exception) {
                                audit.add("Attempt ${active.attempts}: IO_DENIED")
                                // Unexpected IO failures terminate the entire session.
                                cancelled.set(true)
                            }
                        }
                        publish()
                    }
                    endReason = when {
                        cancelled.get() -> "STOPPED"
                        !active.available() -> "EXPIRED_OR_LIMIT"
                        else -> endReason
                    }
                }
            } catch (_: Exception) {
                endReason = "UNAVAILABLE"
            } finally {
                session?.close()
                secret.fill(0)
                val report = "Local transport: $endReason\n" + audit.joinToString("\n") +
                    "\nDeployment: BLOCKED"
                activity.runOnUiThread {
                    cancellation = null
                    if (!activity.isDestroyed) {
                        pairing.text = ""
                        status.text = report
                        stop.isEnabled = false
                        start.isEnabled = true
                    }
                }
            }
        }.start()
    }

    private fun readFrame(
        peer: LocalSocket, session: LocalTransportSession, cancelled: AtomicBoolean
    ): ByteArray? {
        val bytes = ByteArray(LocalTransportSession.requestSize)
        val deadline = SystemClock.elapsedRealtime() + 2_000
        var offset = 0
        while (offset < bytes.size) {
            val remaining = minOf(deadline - SystemClock.elapsedRealtime(), session.remaining())
            if (remaining <= 0 || cancelled.get()) return null
            peer.soTimeout = minOf(remaining, 500).toInt()
            val count = try { peer.inputStream.read(bytes, offset, bytes.size - offset) }
                catch (_: java.io.InterruptedIOException) { return null }
            val descriptors = peer.ancillaryFileDescriptors
            if (!descriptors.isNullOrEmpty()) {
                descriptors.forEach { runCatching { Os.close(it) } }
                return null
            }
            if (count <= 0) return null
            offset += count
        }
        // Exact framing: client must half-close writes; trailing bytes denied.
        val remaining = minOf(deadline - SystemClock.elapsedRealtime(), session.remaining())
        if (remaining <= 0 || cancelled.get()) return null
        peer.soTimeout = minOf(remaining, 500).toInt()
        val extra = try { peer.inputStream.read() }
            catch (_: java.io.InterruptedIOException) { return null }
        val descriptors = peer.ancillaryFileDescriptors
        if (!descriptors.isNullOrEmpty()) {
            descriptors.forEach { runCatching { Os.close(it) } }
            return null
        }
        return if (extra == -1) bytes else null
    }
}
