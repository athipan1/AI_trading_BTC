package org.aitrading.gateway.prototype

import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Binder
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.os.Process
import android.os.SystemClock
import org.aitrading.gateway.synthetic.BinderWire
import org.aitrading.gateway.synthetic.PinnedPeer
import java.security.SecureRandom

/** In-memory authorization, one operator-approved session; never accepts real credentials. */
internal object NativeBinderGate {
    private val timer = Handler(Looper.getMainLooper())
    private var pin: PinnedPeer? = null
    private var session: LocalTransportSession? = null
    private var id: ByteArray? = null
    private var secret: ByteArray? = null
    private var issued = false
    private var report = "Binder IPC: STOPPED"
    private var generation = 0L
    private var diagnostic = "NONE"
    
    @Synchronized fun diagnostic(reason: String) { diagnostic = reason }

    @Synchronized fun arm(context: Context, peer: PinnedPeer): Boolean {
        stop()
        val own = PinnedPeer.resolve(context, PinnedPeer.gateway) ?: return false
        if (peer.name != PinnedPeer.probe || peer.uid == Process.myUid() ||
            peer.certificate == own.certificate || !peer.matches(context, peer.uid)) return false
        val sid = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val key = ByteArray(32).also { SecureRandom().nextBytes(it) }
        pin = peer
        id = sid
        secret = key
        session = LocalTransportSession(sid, key, SystemClock::elapsedRealtime, peer.uid, BinderWire.domain)
        issued = false
        diagnostic = "NONE"
        report = "Binder IPC: ARMED\nApproved Probe UID: ${peer.uid}"
        val epoch = generation
        timer.postDelayed({ expire(epoch) }, BinderWire.lifetimeMs)
        return true
    }

    @Synchronized private fun expire(epoch: Long) {
        if (generation == epoch) stop("EXPIRED")
    }

    @Synchronized fun stop(reason: String = "STOPPED") {
        generation++
        val wasArmed = session != null
        session?.close()
        secret?.fill(0)
        secret = null
        id?.fill(0)
        id = null
        session = null
        pin = null
        issued = false
        if (wasArmed) {
            report = report.replaceFirst("Binder IPC: ARMED", "Binder IPC: $reason")
            report += "\nBinder IPC end: $reason"
        }
    }

    @Synchronized fun status(): String {
        if (session?.let { it.remaining() <= 0 } == true) stop("EXPIRED")
        return report + "\nBinder diagnostic: $diagnostic\nDeployment: BLOCKED"
    }

    @Synchronized fun call(context: Context, uid: Int, code: Int, data: Parcel): ByteArray? {
        val active = session ?: run { diagnostic = "NOT_ARMED"; return null }
        if (active.remaining() <= 0) { stop("EXPIRED"); diagnostic = "NOT_ARMED"; return null }
        val approved = pin ?: return null
        // Verify kernel caller and the exact approved current signing certificate before parsing.
        if (!approved.matches(context, uid)) { diagnostic = "IDENTITY_DENIED"; return null }
        if (data.hasFileDescriptors()) return null
        if (code == BinderWire.handshake) {
            if (issued || data.dataAvail() != 0) return null
            val key = secret ?: return null
            val sid = id ?: return null
            val result = sid + key
            key.fill(0)
            secret = null
            issued = true
            report += "\nHandshake: UID_CERT_APPROVED"
            return result
        }
        if (code != BinderWire.exchange || !issued || !active.begin(uid)) return null
        val raw = if (data.dataAvail() == BinderWire.requestSize * 4) {
            val bytes = ByteArray(BinderWire.requestSize)
            for (index in bytes.indices) {
                val value = data.readInt()
                if (value !in 0..255) {
                    active.receive(byteArrayOf())
                    report += "\nAttempt ${active.attempts}: FRAME_DENIED"
                    if (!active.available()) stop(if (active.remaining() <= 0) "EXPIRED" else "EXHAUSTED")
                    return null
                }
                bytes[index] = value.toByte()
            }
            bytes
        } else byteArrayOf()
        val response = active.receive(raw)
        report += "\nAttempt ${active.attempts}: ${active.lastReason}"
        if (!active.available()) {
            stop(if (active.remaining() <= 0) "EXPIRED" else "EXHAUSTED")
        }
        return response
    }
}

class SyntheticBinderService : Service() {
    private val endpoint = object : Binder() {
        override fun onTransact(code: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (code == IBinder.INTERFACE_TRANSACTION) {
                reply?.writeString(BinderWire.descriptor)
                return true
            }
            if (code != BinderWire.handshake && code != BinderWire.exchange) return false
            if (reply == null || !BinderTransactionPolicy.isSynchronous(flags) || data.dataSize() > 512) {
                NativeBinderGate.diagnostic("TRANSACTION_REJECTED")
                return false
            }
            NativeBinderGate.diagnostic("TRANSACTION_RECEIVED")
            val uid = Binder.getCallingUid()
            val response = try {
                data.enforceInterface(BinderWire.descriptor)
                NativeBinderGate.call(applicationContext, uid, code, data)
            } catch (_: SecurityException) {
                NativeBinderGate.diagnostic("SECURITY_EXCEPTION"); null
            } catch (_: Exception) {
                NativeBinderGate.diagnostic("DISPATCH_EXCEPTION"); null
            }
            reply.writeNoException()
            reply.writeByteArray(response ?: byteArrayOf())
            response?.fill(0)
            return true
        }
    }

    override fun onBind(intent: Intent?): IBinder = endpoint
    override fun onDestroy() {
        NativeBinderGate.stop("SERVICE_DESTROYED")
        super.onDestroy()
    }
}
