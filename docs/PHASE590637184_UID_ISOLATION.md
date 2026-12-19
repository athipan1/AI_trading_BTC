# Phase 5.9.0.6.3.7.18.4 — Synthetic UID and vault verification

Version 0.3-prototype adds synthetic evidence only. No real credentials, new
permissions, IPC, exchange connection, trading authority, runtime restart,
research mutation or credential migration. ObserverPolicy and SyntheticSession
remain unchanged. The existing UID and deployment authority flags stay false.

## Build acceptance

CI retains the existing tests and permission/debuggable checks, performs a clean
build, verifies the package and version in the actual APK against the checked-out
Gradle source, checks DEX report markers and binds the actual checkout SHA to the
APK SHA-256 in apk-provenance.json. The artifact name includes version and full
checkout SHA. For a PR the checked-out SHA may be the GitHub test merge commit.
This metadata is CI provenance, not an embedded signature or hardware attestation.
DEX markers are a stale-build smoke check, not proof of functional security.

Verify the run/commit and archive checksum against GitHub. Extract the artifact
into a new directory, run sha256sum -c apk.sha256, inspect apk-provenance.json
and aapt dump badging, and sign with the same existing prototype key locally.
Compare signing certificate SHA-256 with the previous APK and verify signatures.
Do not uninstall, create a replacement key or install an unverified artifact.

## Device acceptance (native Termux, not PRoot)

With the reviewed checkout and signed APK, run:

    python scripts/android_gateway_canary.py

This creates or verifies a fixed, non-secret 0600 marker in native Termux's
private home. It does not overwrite an existing marker or read the gateway
target. Open the updated gateway app (or close/reopen it if already running).
Expected UI: Keystore round trip PASS, Synthetic protocol PASS, Tampered
ciphertext REJECTED, Keystore key export BLOCKED, Cross-UID open probe DENIED.
The app opens only the fixed synthetic Termux marker path, never reads bytes
from it, and distinguishes EACCES/EPERM from missing/unverified paths. The
vault tamper test flips a bit only in memory; ciphertext on disk is unchanged.
A null encoded key is non-exportability through this API, not proof of
hardware-backed storage or a cross-UID Keystore test.

Run the native canary command again after the gateway has generated its own
encrypted canary. Expect local_marker_verified true and gateway_open_probe
DENIED. Check that the UI UID differs from the native UID, and both positive
local controls passed. The Termux path assumes the standard com.termux package,
primary Android user and standard private home; alternate layouts are unverified.
A denial alone cannot prove the target existed or the complete isolation boundary.
A missing path or other error is UNVERIFIED, never PASS. An unexpected open
must be investigated; do not read the file or relax any permissions.
The app deliberately displays Independent UID UNVERIFIED and Deployment BLOCKED
even when probes pass. Evidence is operator-reviewed, not automatically promoted.
Cross-UID Keystore access and full credential containment are still unverified;
a dedicated synthetic peer test and transport review remain future work.

Keep the existing DRAIN and trading safety gates. Do not use real API keys,
root, chmod, shared storage or a production signing key for these probes.
No actual exchange call or order is made by this phase.
