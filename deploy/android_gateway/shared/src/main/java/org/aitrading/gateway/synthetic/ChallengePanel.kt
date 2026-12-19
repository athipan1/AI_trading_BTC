package org.aitrading.gateway.synthetic

import android.app.Activity
import android.os.Build
import android.text.InputFilter
import android.text.InputType
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/** User-mediated transfer of synthetic ciphertext only. No intents, IPC endpoint, file or network transport. */
internal object ChallengePanel {
    fun attach(activity: Activity, parent: LinearLayout, role: Role) {
        val status = TextView(activity).apply {
            text = "Keystore challenge: checking\nDeployment: BLOCKED"
            isSaveEnabled = false
        }
        val output = TextView(activity).apply {
            setTextIsSelectable(true)
            isSaveEnabled = false
        }
        val input = EditText(activity).apply {
            hint = "Paste peer BTC-KS5 synthetic token only"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or
                InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
            filters = arrayOf(InputFilter { source, start, end, dest, dstart, dend ->
                val size = dest.length - (dend - dstart) + (end - start)
                if (size != 0 && size != ChallengeToken.tokenSize) {
                    dest.subSequence(dstart, dend)
                } else {
                    val candidate = dest.substring(0, dstart) +
                        source.subSequence(start, end) + dest.substring(dend)
                    if (ChallengeToken.acceptsInput(candidate, role.peer)) null
                    else dest.subSequence(dstart, dend)
                }
            })
            isSaveEnabled = false
            if (Build.VERSION.SDK_INT >= 26) {
                importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
                imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            }
            isEnabled = false
        }
        val verify = Button(activity).apply {
            text = "Verify peer synthetic token"
            isEnabled = false
        }
        val result = TextView(activity).apply {
            text = "Peer challenge: UNVERIFIED"
            isSaveEnabled = false
        }
        listOf(status, output, input, verify, result).forEach { parent.addView(it) }

        fun alive() = !activity.isFinishing && !activity.isDestroyed

        Thread {
            val evidence = KeystoreChallenge.prepare(role)
            val token = evidence.token
            activity.runOnUiThread {
                if (alive()) {
                    status.text = "Keystore challenge role: ${role.name}\n" +
                        "Owner alias round trip: ${if (evidence.ownerRoundTrip) "PASS" else "FAILED"}\n" +
                        "Same alias round trip: ${if (evidence.sharedRoundTrip) "PASS" else "FAILED"}\n" +
                        "Peer exclusive alias: ${evidence.peerAlias}\n" +
                        "Source SHA-256: ${token?.let(ChallengeToken::fingerprint) ?: "UNVERIFIED"}\n" +
                        "Copy only the synthetic token below. No credentials."
                    output.text = token ?: "UNVERIFIED"
                    input.isEnabled = token != null
                    verify.isEnabled = token != null
                }
            }
        }.start()
        verify.setOnClickListener {
            val token = input.text.toString()
            input.text.clear()
            if (ChallengeToken.decode(token, role.peer) == null) {
                result.text = "Peer challenge: INVALID_TOKEN"
                return@setOnClickListener
            }
            verify.isEnabled = false
            input.isEnabled = false
            result.text = "Peer challenge: checking"
            Thread {
                val evidence = KeystoreChallenge.verifyPeer(role, token)
                activity.runOnUiThread {
                    if (alive()) {
                        result.text = "Peer challenge: ${evidence.result}\n" +
                            "Received SHA-256: ${evidence.fingerprint ?: "UNVERIFIED"}\n" +
                            "Manual paired evidence required. Deployment: BLOCKED"
                        input.isEnabled = true
                        verify.isEnabled = true
                    }
                }
            }.start()
        }
    }
}
