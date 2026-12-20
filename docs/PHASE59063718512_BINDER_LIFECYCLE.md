# Binder lifecycle acceptance — 0.9-prototype

Synthetic only. No real credentials, network or trading. Deployment remains BLOCKED.

After main CI 4/4, verify APK pair provenance and sign with the existing separate keys. Install updates without uninstalling. Verify both display 0.9-prototype and compare full certificate digests.

1. Arm Gateway, switch to Probe and verify certificate within 90 seconds. Capture five client PASS results and matching Gateway audit. After unbind, expect SERVICE_DESTROYED, not ARMED.
2. Arm again, remain on Gateway for at least 95 seconds. Expect EXPIRED without manual refresh. Switch to Probe and test: HANDSHAKE_DENIED. Capture both screens.
3. Arm again, immediately press Stop Binder session. Expect STOPPED. Test from Probe: HANDSHAKE_DENIED. Capture both screens.
4. Rearm, repeat positive test within 90 seconds. Verify previous timer cannot terminate new authorization (arm again before original deadline, check after original deadline but before new deadline).
5. Stop the session. Report any mismatch as FAIL or UNVERIFIED. The existing client sends five attempts; six-attempt exhaustion is covered by JVM tests, not proven on device by this sequence.

Do not claim device acceptance from CI alone. Termux integration and cross-UID Keystore remain separate gates.
