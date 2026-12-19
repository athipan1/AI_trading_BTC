package org.aitrading.gateway.prototype

import android.app.Activity
import android.os.Bundle
import android.os.Build
import android.os.Process
import android.widget.TextView
import android.text.method.ScrollingMovementMethod
import android.view.WindowInsets

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val view = TextView(this).apply {
            setPadding(32, 64, 32, 32)
            movementMethod = ScrollingMovementMethod()
            text = "Synthetic prototype: checking local canary"
        }
        view.setOnApplyWindowInsetsListener { v, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                v.setPadding(32 + safe.left, 32 + safe.top, 32 + safe.right, 32 + safe.bottom)
            }
            insets
        }
        setContentView(view)
        view.requestApplyInsets()
        // No intent extras, deep links, credential input or exported service.
        Thread {
            val vault = CanaryVault.evaluate(applicationContext)
            val isolation = IsolationProbe.collect(applicationContext, vault.roundTrip)
            val protocol = SyntheticSession.selfTest()
            val report = "BTC Security Gateway 0.4-prototype\nSynthetic prototype only\nUID: ${Process.myUid()}\nSDK: ${Build.VERSION.SDK_INT}" +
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
                "Independent UID: UNVERIFIED\nDeployment: BLOCKED\nNo network or trading"
            runOnUiThread { if (!isFinishing && !isDestroyed) view.text = report }
        }.start()
    }
}
