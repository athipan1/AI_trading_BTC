package org.aitrading.gateway.prototype

import android.app.Activity
import android.app.AlertDialog
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import org.aitrading.gateway.synthetic.PinnedPeer

internal class NativeBinderPanel(private val activity: Activity, parent: LinearLayout) {
    private val status = TextView(activity).apply { text = NativeBinderGate.status() }
    init {
        parent.addView(status)
        parent.addView(Button(activity).apply {
            text = "Review Probe certificate and arm Binder"
            setOnClickListener {
                val peer = PinnedPeer.resolve(activity, PinnedPeer.probe)
                if (peer == null) {
                    status.text = "Binder IPC: PROBE_UNVERIFIED\nDeployment: BLOCKED"
                } else {
                    AlertDialog.Builder(activity)
                        .setTitle("Approve synthetic Probe for 90 seconds")
                        .setMessage("Compare the entire SHA-256 against the locally verified Probe APK.\nUID: ${peer.uid}\n${peer.certificate}")
                        .setNegativeButton("Cancel", null)
                        .setPositiveButton("Certificate matches") { _, _ ->
                            status.text = if (NativeBinderGate.arm(activity, peer)) NativeBinderGate.status()
                                else "Binder IPC: PIN_DENIED\nDeployment: BLOCKED"
                        }.show()
                }
            }
        })
        parent.addView(Button(activity).apply {
            text = "Refresh Binder audit"
            setOnClickListener { refresh() }
        })
        parent.addView(Button(activity).apply {
            text = "Stop Binder session"
            setOnClickListener { close() }
        })
    }
    fun refresh() { status.text = NativeBinderGate.status() }
    fun close() { NativeBinderGate.stop(); refresh() }
}
