package org.aitrading.gateway.securityprobe

import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.IBinder
import android.os.Parcel
import android.os.Process
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.aitrading.gateway.synthetic.BinderWire
import org.aitrading.gateway.synthetic.PinnedPeer
import java.security.SecureRandom

internal class BinderClientPanel(private val activity: Activity, parent: LinearLayout) {
    private val status = TextView(activity).apply { text = "Native Binder client: READY\nTermux integration: UNVERIFIED" }
    private val start = Button(activity).apply { text = "Review Gateway certificate and test Binder" }
    private var connection: ServiceConnection? = null
    private var bound = false
    @Volatile private var generation = 0L

    private val privateStatus = TextView(activity).apply { text = "Private Binder negative test: UNVERIFIED" }
    private val privateStart = Button(activity).apply { text = "Test private Binder isolation" }
    private var privateConnection: ServiceConnection? = null

    private fun finishPrivate(callback: ServiceConnection, result: String) {
        if (privateConnection !== callback) return
        privateConnection = null
        val released = runCatching { activity.unbindService(callback) }.isSuccess
        privateStatus.text = "Private Binder negative test: $result\nCleanup: ${if (released) "RELEASED" else "UNCONFIRMED"}"
        privateStart.isEnabled = true
    }

    private fun testPrivate() {
        if (privateConnection != null || connection != null) return
        val peer = PinnedPeer.resolve(activity, PinnedPeer.gateway)
        val own = PinnedPeer.resolve(activity, PinnedPeer.probe)
        if (peer == null || own == null || peer.uid == Process.myUid() || peer.certificate == own.certificate) {
            privateStatus.text = "Private Binder negative test: IDENTITY_UNVERIFIED"
            return
        }
        val target = ComponentName(peer.name, "org.aitrading.gateway.prototype.TermuxDiagnosticService")
        @Suppress("DEPRECATION")
        val info = runCatching { activity.packageManager.getServiceInfo(target, 0) }.getOrNull()
        if (info == null || info.applicationInfo.uid != peer.uid || !info.enabled || !peer.matches(activity, peer.uid)) {
            privateStatus.text = "Private Binder negative test: TARGET_UNVERIFIED"
            return
        }
        if (info.exported) {
            privateStatus.text = "Private Binder negative test: FAILED_EXPORTED"
            return
        }
        privateStart.isEnabled = false
        val callback = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                finishPrivate(this, "FAILED_CONNECTED")
            }
            override fun onServiceDisconnected(name: ComponentName) { finishPrivate(this, "UNVERIFIED_DISCONNECTED") }
            override fun onBindingDied(name: ComponentName) { finishPrivate(this, "UNVERIFIED_BINDING_DIED") }
            override fun onNullBinding(name: ComponentName) { finishPrivate(this, "FAILED_NULL_BINDING") }
        }
        privateConnection = callback
        privateStatus.text = "Private Binder negative test: CONNECTING"
        try {
            if (!activity.bindService(Intent().setComponent(target), callback, Context.BIND_AUTO_CREATE)) {
                finishPrivate(callback, "UNVERIFIED_BIND_FALSE")
            } else {
                privateStatus.postDelayed({ finishPrivate(callback, "FAILED_BIND_ACCEPTED_NO_CALLBACK") }, 5_000)
            }
        } catch (_: SecurityException) {
            finishPrivate(callback, if (peer.matches(activity, peer.uid)) "SECURITY_EXCEPTION_DENIED" else "IDENTITY_UNVERIFIED")
        } catch (_: Exception) {
            finishPrivate(callback, "UNVERIFIED_EXCEPTION")
        }
    }

    init {
        parent.addView(privateStatus)
        parent.addView(privateStart)
        privateStart.setOnClickListener { testPrivate() }
        parent.addView(status)
        parent.addView(start)
        start.setOnClickListener {
            val peer = PinnedPeer.resolve(activity, PinnedPeer.gateway)
            val own = PinnedPeer.resolve(activity, PinnedPeer.probe)
            if (peer == null || own == null || peer.uid == Process.myUid() || peer.certificate == own.certificate) {
                status.text = "Native Binder client: IDENTITY_UNVERIFIED"
            } else {
                AlertDialog.Builder(activity).setTitle("Verify Gateway identity")
                    .setMessage("Compare full SHA-256 with locally verified Gateway APK.\nUID: ${peer.uid}\n${peer.certificate}")
                    .setNegativeButton("Cancel", null)
                    .setPositiveButton("Certificate matches") { _, _ -> bind(peer) }.show()
            }
        }
    }

    private fun bind(peer: PinnedPeer) {
        if (privateConnection != null || connection != null || !peer.matches(activity, peer.uid)) return
        val epoch = ++generation
        start.isEnabled = false
        status.text = "Native Binder client: CONNECTING"
        val callback = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                if (epoch != generation) return
                if (name.packageName != peer.name || name.className != BinderWire.service ||
                    !peer.matches(activity, peer.uid)) {
                    finish(epoch, "IDENTITY_DENIED")
                    return
                }
                Thread {
                    val result = try { exercise(binder, peer, epoch) } catch (e: RpcFailure) { "UNVERIFIED/${e.stage}/${e.kind}" }
                    catch (_: Exception) { "UNVERIFIED/CLIENT_INTERNAL" }
                    activity.runOnUiThread { finish(epoch, result) }
                }.start()
            }
            override fun onServiceDisconnected(name: ComponentName) { finish(epoch, "DISCONNECTED") }
            override fun onBindingDied(name: ComponentName) { finish(epoch, "BINDING_DIED") }
            override fun onNullBinding(name: ComponentName) { finish(epoch, "NULL_BINDING") }
        }
        connection = callback
        try {
            val intent = Intent().setComponent(ComponentName(peer.name, BinderWire.service))
            bound = activity.bindService(intent, callback, Context.BIND_AUTO_CREATE)
            if (!bound) finish(epoch, "BIND_DENIED")
            else status.postDelayed({ finish(epoch, "TIMEOUT_UNVERIFIED") }, 15_000)
        } catch (_: Exception) { finish(epoch, "BIND_UNVERIFIED") }
    }

    private fun finish(epoch: Long, result: String) {
        if (epoch != generation) return
        close()
        if (!activity.isDestroyed) {
            status.text = "Native Binder client: $result\nTermux integration: UNVERIFIED\nDeployment: BLOCKED"
            start.isEnabled = true
        }
    }

    fun close() {
        privateConnection?.let { finishPrivate(it, "UNVERIFIED_CLOSED") }
        generation++
        if (bound) connection?.let { runCatching { activity.unbindService(it) } }
        bound = false
        connection = null
    }

    private class RpcFailure(val stage: String, val kind: String) : Exception()

    private fun rpc(binder: IBinder, peer: PinnedPeer, code: Int, frame: ByteArray, size: Int, epoch: Long): ByteArray {
        var stage = "PRE_IDENTITY"
        if (epoch != generation || !peer.matches(activity, peer.uid)) throw RpcFailure(stage, "DENIED")
        val input = Parcel.obtain()
        val output = Parcel.obtain()
        try {
            stage = "ENCODE"
            input.writeInterfaceToken(BinderWire.descriptor)
            frame.forEach { input.writeInt(it.toInt() and 255) }
            stage = if (code == BinderWire.handshake) "HANDSHAKE_TRANSACTION" else "EXCHANGE_TRANSACTION"
            if (!binder.transact(code, input, output, 0)) throw RpcFailure(stage, "RETURNED_FALSE")
            stage = "REPLY_BOUNDS"
            check(output.dataSize() <= 128 && !output.hasFileDescriptors())
            stage = "REPLY_EXCEPTION"
            output.readException()
            stage = "REPLY_DECODE"
            val response = requireNotNull(output.createByteArray())
            check(output.dataAvail() == 0 && (response.isEmpty() || response.size == size))
            stage = "POST_IDENTITY"
            check(epoch == generation && peer.matches(activity, peer.uid))
            return response
        } catch (e: RpcFailure) { throw e }
        catch (_: SecurityException) { throw RpcFailure(stage, "SECURITY_EXCEPTION") }
        catch (_: android.os.RemoteException) { throw RpcFailure(stage, "REMOTE_EXCEPTION") }
        catch (_: Exception) { throw RpcFailure(stage, "VALIDATION_EXCEPTION") }
        finally { input.recycle(); output.recycle() }
    }

    private fun exercise(binder: IBinder, peer: PinnedPeer, epoch: Long): String {
        val initial = rpc(binder, peer, BinderWire.handshake, byteArrayOf(), BinderWire.handshakeSize, epoch)
        if (initial.size != BinderWire.handshakeSize) return "HANDSHAKE_DENIED"
        val id = initial.copyOfRange(0, 16)
        val key = initial.copyOfRange(16, 48)
        initial.fill(0)
        try {
            fun frame(counter: Long, op: Byte = 1) = BinderWire.frame(
                key, id, counter, ByteArray(16).also { SecureRandom().nextBytes(it) }, op)
            val first = frame(1)
            val altered = frame(2).apply { this[56] = (this[56].toInt() xor 1).toByte() }
            val cases = listOf(first to true, first to false, altered to false,
                frame(2, 2) to false, frame(3) to true)
            val names = listOf("Mutual authentication", "Replay denial", "Tampered MAC denial",
                "Unsupported operation denial", "Fresh authenticated request")
            val report = mutableListOf("Gateway UID: ${peer.uid}", "Probe UID: ${Process.myUid()}")
            cases.forEachIndexed { index, (request, expected) ->
                val response = rpc(binder, peer, BinderWire.exchange, request, BinderWire.responseSize, epoch)
                val pass = if (expected) BinderWire.verify(key, id, request, response) else response.isEmpty()
                report.add("${names[index]}: ${if (pass) "PASS" else "FAILED"}")
                if (!pass) return report.joinToString("\n")
            }
            report.add("Client evidence: PASS; compare Gateway audit")
            return report.joinToString("\n")
        } finally { key.fill(0) }
    }
}
