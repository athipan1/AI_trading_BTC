# Phase 5.9.0.6.3.7.18.1.1 — Android restricted discovery

Run python -m app.auto_trading.android_boundary on native Termux.
Existing candidate, stage, schema version and exit code semantics remain unchanged.
New prototype_compatible is only a hardware/runtime heuristic for a synthetic
prototype, not deployment permission. Unknown SELinux mode is not enforcing.
Known permissive or disabled mode rejects even prototype compatibility.

Structured probe statuses distinguish denied, unavailable, timeout and failed
commands. Raw diagnostics are not emitted. Only fixed commands are allowed.
Package manager receives fixed ANDROID_ROOT and ANDROID_DATA in addition to
the minimal environment; actual device compatibility remains to be tested.
No inherited secrets or arbitrary environment values are passed.
Only the SELinux domain from the current process context is reported;
it does not prove enforcement or independent UID isolation.

Next phase may build a synthetic companion APK without real credentials.
Independent UID, cross-UID canaries, signed APK provenance, private storage,
Keystore and transport must be verified before credential migration.
Work profile advertisement does not prove provisioning.
All authority flags remain false. Keep DRAIN; no restart, stop, order,
credential revocation or research state changes.
