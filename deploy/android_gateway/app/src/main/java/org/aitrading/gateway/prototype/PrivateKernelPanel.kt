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
    private var sessionId: String? = null
    private val copy = Button(activity).apply { text = "Copy runtime diagnostics"; isEnabled = false }
    private var cancellation: java.util.concurrent.atomic.AtomicBoolean? = null

    init {
        parent.addView(status)
        parent.addView(start)
        parent.addView(deathStart)
        parent.addView(copy)
        copy.setOnClickListener {
            val report = TextView(activity).apply {
                text = status.text.toString()
                setTextIsSelectable(true)
                setPadding(24, 16, 24, 16)
            }
            val scroll = android.widget.ScrollView(activity).apply { addView(report) }
            android.app.AlertDialog.Builder(activity)
                .setTitle("Select and copy synthetic diagnostics")
                .setView(scroll)
                .setPositiveButton("Close", null)
                .show()
        }
        start.setOnClickListener { begin(false) }
        deathStart.setOnClickListener { begin(true) }
    }

    private fun finish(c: ServiceConnection, result: String) {
        if (connection !== c) return
        connection = null
        cancellation?.set(true)
        cancellation = null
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
            val id = sessionId
            val evidence = if (id == null) "" else runCatching { KernelEvidence.read(activity.noBackupFilesDir, id) }.getOrDefault("")
            status.text = result + "\nSession: $id\nService evidence: " + evidence.ifEmpty { "UNVERIFIED" } + "\nDeath recipient cleanup: " + (if (unlink) "RELEASED" else "UNVERIFIED") +
                "\nBinding cleanup: " + (if (unbind) "RELEASED" else "UNVERIFIED") + "\nDeployment: BLOCKED"
            copy.isEnabled = true
            start.isEnabled = true
            deathStart.isEnabled = true
        }
    }

    private fun begin(deathTest: Boolean) {
        if (closed || connection != null) return
        if (!lease.acquire()) { status.text = "Previous worker still active: BLOCKED"; return }
        sessionId = java.util.UUID.randomUUID().toString()
        copy.isEnabled = false
        // Only remove old evidence after acquiring the exclusive worker lease.
        activity.noBackupFilesDir.listFiles()?.filter { it.name.startsWith("kernel-evidence-") }?.forEach { it.delete() }
        start.isEnabled = false
        deathStart.isEnabled = false
        status.text = "Private kernel IPC: RUNNING"
        val c = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                if (connection !== this || remote != null) return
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
                val cancelled = java.util.concurrent.atomic.AtomicBoolean(false)
                cancellation = cancelled
                try {
                    Thread {
                        var result = "Private kernel IPC: UNVERIFIED"
                        try { result = exercise(binder, cancelled) }
                        catch (e: Exception) { result = "Private kernel IPC: UNVERIFIED (${e.javaClass.simpleName})" }
                        finally {
                            handler.post { lease.finishWorker(); finish(current, result) }
                        }
                    }.start()
                } catch (_: Exception) {
                    lease.finishWorker()
                    finish(current, "Worker start: UNVERIFIED")
                }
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
                action = if (deathTest) TermuxDiagnosticService.DEATH_TEST else KernelEvidence.ACTION_PREFIX + sessionId
            }, c, Context.BIND_AUTO_CREATE)) {
                finish(c, "Private kernel IPC: BIND_FALSE")
            } else handler.postDelayed(task, 10000)
        } catch (_: Exception) { finish(c, "Private kernel IPC: BIND_UNVERIFIED") }
    }

    private fun exercise(binder: IBinder, cancelled: java.util.concurrent.atomic.AtomicBoolean): String {
        val results = mutableListOf<String>()
        var detail = ""
        fun valid(): Boolean {
            val data = Parcel.obtain()
            val reply = Parcel.obtain()
            try {
                if (!binder.transact(IBinder.FIRST_CALL_TRANSACTION, data, reply, 0)) { detail = "transaction rejected"; return false }
                reply.readException()
                val value = reply.readString()
                val identity = PrivateKernelIdentity.matches(value, Process.myUid(), Process.myPid())
                val remaining = reply.dataAvail()
                detail = "identity=$identity remaining=$remaining expectedUid=${Process.myUid()} expectedPid=${Process.myPid()}"
                return identity && remaining == 0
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
            detail = ""
            val ok = if (cancelled.get()) false else try { test() } catch (e: Exception) { detail = e.javaClass.simpleName; false }
            results.add("$name: " + if (ok) "PASS" else "NOT_PASS")
            if (detail.isNotEmpty()) results.add("Client diagnostic: $detail")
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
        val overall = if (results.count { it.endsWith(": PASS") } == 7) "PASS" else "NOT_PASS"
        return "Private kernel IPC: $overall\n" + results.joinToString("\n") +
            "\nNull reply / flags: LOCAL POLICY ONLY\nBinder death: NOT EXERCISED\nTermux integration: UNVERIFIED"
    }

    fun close() {
        closed = true
        connection?.let { finish(it, "Closed") }
    }
}
