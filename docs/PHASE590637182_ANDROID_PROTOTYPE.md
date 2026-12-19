# Phase 5.9.0.6.3.7.18.2 — Synthetic Android gateway prototype

Audit: android_boundary.py and futures_gateway.py remain unchanged. The latter
accepts only the exact exposure request. The new Kotlin policy mirrors that
request and models three GET paths, but never contacts an exchange.

The standalone module uses SDK 36, min SDK 23, JDK 17 and Gradle 8.13.
No Internet permission, service, receiver, provider, shared UID, credential
input, backup or network listener. Only the launcher activity is exported;
it ignores intent contents. A fresh random 32-byte canary is encrypted with
Android Keystore AES-GCM and stored atomically in noBackupFilesDir. The UI
shows only local UID, SDK and round-trip status. This is not attestation of
hardware-backed keys, independent UID or cross-UID containment.

CI runs JVM tests and builds an unsigned release APK, checks its permissions,
and uploads it with SHA-256. Unsigned APK is not installable until separately
signed; do not use a production signing key in CI. Review provenance and
signing before synthetic device acceptance. No real API keys or migration.
No transport until the next phase; no authority changes. Keep DRAIN.
PackageManager feature probe remains unresolved on the target device.
No changes to Python execution, accounting, research or existing workflows.
