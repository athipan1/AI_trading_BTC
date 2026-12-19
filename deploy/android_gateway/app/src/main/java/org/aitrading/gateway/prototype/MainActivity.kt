package org.aitrading.gateway.prototype

import android.app.Activity
import android.os.Bundle
import android.os.Build
import android.os.Process
import android.widget.TextView

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val view = TextView(this).apply {
            setPadding(32, 64, 32, 32)
            text = "Synthetic prototype: checking local canary"
        }
        setContentView(view)
        // No intent extras, deep links, credential input or exported service.
        Thread {
            val passed = CanaryVault.selfTest(applicationContext)
            val report = "Synthetic prototype only\nUID: ${Process.myUid()}\nSDK: ${Build.VERSION.SDK_INT}" +
                "\nKeystore round trip: ${if (passed) "PASS" else "FAILED"}\n" +
                "Independent UID: UNVERIFIED\nDeployment: BLOCKED\nNo network or trading"
            runOnUiThread { if (!isFinishing && !isDestroyed) view.text = report }
        }.start()
    }
}
