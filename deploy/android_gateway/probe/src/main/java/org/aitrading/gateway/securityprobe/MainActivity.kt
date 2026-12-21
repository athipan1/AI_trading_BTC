package org.aitrading.gateway.securityprobe

import android.app.Activity
import android.os.Build
import android.os.Bundle
import android.os.Process
import android.view.WindowInsets
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.aitrading.gateway.synthetic.ChallengePanel
import org.aitrading.gateway.synthetic.Role

class MainActivity : Activity() {
    private var binderClient: BinderClientPanel? = null

    override fun onDestroy() {
        binderClient?.close()
        super.onDestroy()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val parent = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 64, 32, 32)
            isSaveFromParentEnabled = false
        }
        val scroll = ScrollView(this).apply { addView(parent) }
        scroll.setOnApplyWindowInsetsListener { _, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val safe = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                parent.setPadding(32 + safe.left, 32 + safe.top, 32 + safe.right, 32 + safe.bottom)
            }
            insets
        }
        parent.addView(TextView(this).apply {
            text = "BTC Security Probe 0.15-prototype\nSynthetic prototype only\nUID: ${Process.myUid()}\n" +
                "SDK: ${Build.VERSION.SDK_INT}\nCross-UID Keystore: UNVERIFIED\n" +
                "Independent UID: UNVERIFIED\nDeployment: BLOCKED\nNo network or trading"
        })
        setContentView(scroll)
        scroll.requestApplyInsets()
        binderClient = BinderClientPanel(this, parent)
        ChallengePanel.attach(this, parent, Role.PROBE)
    }
}
