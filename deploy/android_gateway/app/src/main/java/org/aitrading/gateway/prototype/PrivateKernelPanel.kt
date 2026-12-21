package org.aitrading.gateway.prototype

import android.app.Activity
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.os.ParcelFileDescriptor
import android.os.Process
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView

/** Explicit owner-only synthetic IPC; no external binding or trust changes. */
internal class PrivateKernelPanel(private val activity: Activity, parent: LinearLayout) {
    companion object { private val lease = PrivateKernelLease() }
    private val handler = Handler(Looper.getMainLooper())
    private val status = TextView(activity).apply { text = "Private kernel IPC: UNVERIFIED" }
    private val start = Button(activity).apply { text = "Run private kernel IPC test" }
    private val deathStart = Button(activity).apply { text = "Run controlled private Binder death test" }
    private var connection: ServiceConnection? = null
    private var remote: IBinder? = null
    private var recipient: IBinder.DeathRecipient? = null
    private var timeout: Runnable? = null
    private var closed = false

    init {
        parent.addView(status)
        parent.addView(start)
        parent.addView(deathStart)
        start.setOnClickListener { begin(false) }
        deathStart.setOnClickListener { begin(true) }
    }

    private fun finish(c: ServiceConnection, result: String) {
        if (connection !== c) return
        connection = null
        lease.finishSession()
        timeout?.let { handler.removeCallbacks(it) }
        timeout = null
        val b = remote
        val d = recipient
        remote = null
        recipient = null
        val unlink = if (b != null && d != null) runCatching { b.unlinkToDeath(d, 0) }.getOrDefault(false) else true
        val unbind = runCatching { activity.unbindService(c) }.isSuccess
        if (!closed) {
            status.text = result + "\nDeath recipient cleanup: " + (if (unlink) "RELEASED" else "UNVERIFIED") +
                "\nBinding cleanup: " + (if (unbind) "RELEASED" else "UNVERIFIED") + "\nDeployment: BLOCKED"
            start.isEnabled = true
            deathStart.isEnabled = true
        }
    }

    private fun begin(deathTest: Boolean) {
        if (closed || connection != null) return
        if (!lease.acquire()) { status.text = "Previous worker still active: BLOCKED"; return }
        start.isEnabled = false
        deathStart.isEnabled = false
        status.text = "Private kernel IPC: RUNNING"
        val c = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                if (connection !== this) return
                val current = this
                remote = binder
                val death = IBinder.DeathRecipient {
                    handler.post { finish(current, if (deathTest) "Binder death: OBSERVED" else "Binder death: OBSERVED; test interrupted") }
                }
                try {
                    binder.linkToDeath(death, 0)
                    recipient = death
                } catch (_: Exception) {
                    finish(current, "Death monitoring: UNVERIFIED")
                    return
                }
                if (deathTest) {
                    status.text = "Death recipient registered; waiting for private process death"
                    return
                }
                if (!lease.startWorker()) { finish(current, "Worker lease: BLOCKED"); return }
                Thread {
                    val result = try { exercise(binder) } catch (_: Exception) { "Private kernel IPC: UNVERIFIED" }
                    handler.post { lease.finishWorker(); finish(current, result) }
                }.start()
            }
            override fun onServiceDisconnected(name: ComponentName) {
                if (!deathTest) finish(this, "Service disconnected: OBSERVED")
            }
            override fun onBindingDied(name: ComponentName) = finish(this, "Binding died: OBSERVED")
            override fun onNullBinding(name: ComponentName) = finish(this, "Null binding: FAILED")
        }
        connection = c
        val task = Runnable { finish(c, "Private kernel IPC: TIMEOUT (UNVERIFIED)") }
        timeout = task
        try {
            if (!activity.bindService(Intent(activity, TermuxDiagnosticService::class.java).apply {
                if (deathTest) action = TermuxDiagnosticService.DEATH_TEST
            }, c, Context.BIND_AUTO_CREATE)) {
                finish(c, "Private kernel IPC: BIND_FALSE")
            } else handler.postDelayed(task, 10000)
        } catch (_: Exception) { finish(c, "Private kernel IPC: BIND_UNVERIFIED") }
    }

    private fun exercise(binder: IBinder): String {
        val results = mutableListOf<String>()
        fun valid(): Boolean {
            val data = Parcel.obtain()
            val reply = Parcel.obtain()
            try {
                if (!binder.transact(IBinder.FIRST_CALL_TRANSACTION, data, reply, 0)) return false
                reply.readException()
                return PrivateKernelIdentity.matches(reply.readString(), Process.myUid(), Process.myPid()) &&
                    reply.dataAvail() == 0
            } finally { data.recycle(); reply.recycle() }
        }
        fun rejected(code: Int = IBinder.FIRST_CALL_TRANSACTION, fill: (Parcel) -> Unit = {}): Boolean {
            val data = Parcel.obtain()
            val reply = Parcel.obtain()
            try {
                fill(data)
                return !binder.transact(code, data, reply, 0) && reply.dataSize() == 0
            } finally { data.recycle(); reply.recycle() }
        }
        fun record(name: String, test: () -> Boolean) {
            val ok = try { test() } catch (_: Exception) { false }
            results.add("$name: " + if (ok) "PASS" else "NOT_PASS")
        }
        record("Kernel caller UID/PID and remote PID") { valid() }
        record("Wrong code rejected") { rejected(code = 2) }
        record("Recovery after code") { valid() }
        record("Payload rejected") { rejected { it.writeInt(1) } }
        record("Recovery after payload") { valid() }
        record("FD payload rejected") {
            val pipe = ParcelFileDescriptor.createPipe()
            try { rejected { it.writeFileDescriptor(pipe[0].fileDescriptor) } }
            finally { try { pipe[0].close() } finally { pipe[1].close() } }
        }
        record("Recovery after FD") { valid() }
        val overall = if (results.all { it.endsWith(": PASS") }) "PASS" else "NOT_PASS"
        return "Private kernel IPC: $overall\n" + results.joinToString("\n") +
            "\nNull reply / flags: LOCAL POLICY ONLY\nBinder death: NOT EXERCISED\nTermux integration: UNVERIFIED"
    }

    fun close() {
        closed = true
        connection?.let { finish(it, "Closed") }
    }
}
