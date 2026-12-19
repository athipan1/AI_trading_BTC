package org.aitrading.gateway.prototype

import android.app.Activity
import android.os.Bundle
import android.os.Build
import android.os.Process
import android.widget.TextView
import android.view.WindowInsets

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val view = TextView(this).apply {
            setPadding(32, 64, 32, 32)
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
            val isolation = IsolationProbe.termuxCanary()
            val protocol = SyntheticSession.selfTest()
            val report = "BTC Security Gateway 0.3-prototype\nSynthetic prototype only\nUID: ${Process.myUid()}\nSDK: ${Build.VERSION.SDK_INT}" +
                "\nKeystore round trip: ${if (vault.roundTrip) "PASS" else "FAILED"}\n" +
                "Synthetic protocol: ${if (protocol) "PASS" else "FAILED"}\n" +
                "Tampered ciphertext: ${if (vault.tamperRejected) "REJECTED" else "FAILED"}\n" +
                "Keystore key export: ${if (vault.nonExportable) "BLOCKED" else "UNVERIFIED"}\n" +
                "Cross-UID open probe: $isolation\n" +
                "Independent UID: UNVERIFIED\nDeployment: BLOCKED\nNo network or trading"
            runOnUiThread { if (!isFinishing && !isDestroyed) view.text = report }
        }.start()
    }
}
