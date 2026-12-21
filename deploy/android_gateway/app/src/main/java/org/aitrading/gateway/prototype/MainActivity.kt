package org.aitrading.gateway.prototype

import android.app.Activity
import android.os.Bundle
import android.os.Build
import android.os.Process
import android.widget.TextView
import android.widget.LinearLayout
import android.widget.ScrollView
import org.aitrading.gateway.synthetic.ChallengePanel
import org.aitrading.gateway.synthetic.Role
import android.view.WindowInsets

class MainActivity : Activity() {
    private var kernelPanel: PrivateKernelPanel? = null
    private var transport: NativeBinderPanel? = null

    override fun onDestroy() {
        kernelPanel?.close()
        transport?.close()
        super.onDestroy()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val parent = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 64, 32, 32)
            isSaveFromParentEnabled = false
        }
        val view = TextView(this).apply {
            text = "Synthetic prototype: checking local canary"
        }
        parent.addView(view)
        val scroll = ScrollView(this).apply { addView(parent) }
        scroll.setOnApplyWindowInsetsListener { _, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                parent.setPadding(32 + safe.left, 32 + safe.top, 32 + safe.right, 32 + safe.bottom)
            }
            insets
        }
        setContentView(scroll)
        scroll.requestApplyInsets()
        transport = NativeBinderPanel(this, parent)
        val ownerStatus = TextView(this).apply { text = "Owner local dispatch self-test: UNVERIFIED" }
        parent.addView(ownerStatus)
        parent.addView(android.widget.Button(this).apply {
            text = "Run owner transaction self-test"
            setOnClickListener { ownerStatus.text = PrivateTransactionSelfTest.run() }
        })
        kernelPanel = PrivateKernelPanel(this, parent)
        ChallengePanel.attach(this, parent, Role.GATEWAY)
        // No intent extras, deep links or credential input; only gated synthetic Binder service.
        Thread {
            val vault = CanaryVault.evaluate(applicationContext)
            val isolation = IsolationProbe.collect(applicationContext, vault.roundTrip)
            val protocol = SyntheticSession.selfTest()
            val report = "BTC Security Gateway 0.17-prototype\nSynthetic prototype only\nUID: ${Process.myUid()}\nSDK: ${Build.VERSION.SDK_INT}" +
                "\nKeystore round trip: ${if (vault.roundTrip) "PASS" else "FAILED"}\n" +
                "Synthetic protocol: ${if (protocol) "PASS" else "FAILED"}\n" +
                "Tampered ciphertext: ${if (vault.tamperRejected) "REJECTED" else "FAILED"}\n" +
                "Keystore key export: ${if (vault.nonExportable) "BLOCKED" else "UNVERIFIED"}\n" +
                "Cross-UID open probe: ${isolation.primary.result}/${isolation.primary.errno}\n" +
                "Alternate probe: ${isolation.alternate.result}/${isolation.alternate.errno}\n" +
                "Owner canary: ${isolation.localOwner}\n" +
                "Owner path: ${isolation.localPath}\n" +
                "Owner aliases: ${isolation.localAliasOwners}\n" +
                "Negative control: ${isolation.negativeControl}\n" +
                "Peer roots: ${isolation.peerRoots}\n" +
                "Mount namespace: ${isolation.namespace}\n" +
                "Selected mounts: ${isolation.mounts}\n" +
                "Cross-UID Keystore: UNVERIFIED\n" +
                "Independent UID: UNVERIFIED\nDeployment: BLOCKED\nUnix socket: RETIRED (EACCES)\nNative Binder prototype; no internet or trading"
            val identity = TermuxIdentityDiagnostic.report(applicationContext)
            runOnUiThread { if (!isFinishing && !isDestroyed) view.text = report + "\n\n" + identity }
        }.start()
    }
}
