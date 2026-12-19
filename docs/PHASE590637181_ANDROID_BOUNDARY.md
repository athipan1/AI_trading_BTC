# Phase 5.9.0.6.3.7.18.1 — Android capability discovery

Run from trusted native Termux:
    python -m app.auto_trading.android_boundary
    python -m pytest tests/test_phase590637181_android_boundary.py

The audit uses existing native Android detection and fixed read-only system
commands with a minimal child environment and five-second timeout each.
It reports UID, SDK, ABI, SELinux mode, advertised managed-user/device-admin
features and build-tool presence. It does not read credentials, contact
Binance, enumerate users, create profiles, install packages, or change state.
Missing or denied observations remain unverified. Tool presence is not
proof of a working build environment.

A companion candidate is a preliminary heuristic: native Android, matching
unprivileged real/effective UID, SDK >= 23, known ABI and enforcing SELinux.
SDK 23 is a discovery floor, not a final APK minimum SDK decision.
Exit 0 means candidate only, not permission to deploy. Exit 1 means
capability unverified. Advertised managed-user support is not proof that
a work profile exists or can be provisioned. No isolation or trading
authority flags can become true.

Next: independently signed companion app, distinct UID, private storage,
Keystore-backed encryption, authenticated fixed-operation transport,
synthetic canary tests in both directions and background lifecycle tests.
Reuse the existing Hermes security_probe for its separate agent scope.
Do not move existing secrets until a reviewed migration plan exists.
Legacy credentials and execution fencing remain independent blockers.
Keep DRAIN; do not stop, restart or resume any trading process.
