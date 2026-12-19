# Phase 5.9.0.6.3.7.18.4.1 — Android namespace diagnostics

Version 0.4-prototype retains the offline synthetic-only boundary. No changes
to execution authority, manifest permissions, IPC, signing keys, network,
research, trading engine or actual credentials.

## Paired device evidence

After verifying CI, exact main artifact, checksum, APK provenance and signing
certificate as in Phase 18.4, install as an update, not a fresh app. On native
Termux, from the reviewed repository checkout:

    python -m scripts.android_gateway_namespace

This prepares or validates only the existing synthetic marker and reports both
fixed data-root aliases, owner UID and inode/device agreement, the errno of a
deliberately absent local control, peer package-root metadata and fixed peer
canary open results. No peer file bytes are read. The process mount namespace
identifier and selected mountpoint/filesystem names are reported when available.
No full mount table is emitted. Exit zero means evidence collection, not PASS.

Open the updated Gateway and capture the complete report. It uses the actual
Context.noBackupFilesDir path, compares local owner metadata to both aliases,
requires the local cryptographic round trip, and reports the corresponding
negative control, peer root/open errors and namespace observations. It does not
create the negative-control file. A missing or inaccessible namespace field is
UNVERIFIED, not grounds to loosen device policy.

Repeat native diagnostics while Gateway remains installed and the canary exists.
Compare both UIDs, owner controls, matching alias identities and exact peer
paths. Both local controls should verify, both negative controls should report
ENOENT, and neither peer open may unexpectedly succeed. DENIED (EACCES or EPERM)
is evidence of access denial. ENOENT on the peer root and canary with positive
owner controls is consistent with namespace hiding, not independent proof of
the mechanism; different namespace IDs and relevant tmpfs/bind mount observations
strengthen this interpretation but cannot establish all security properties.
Missing paths, wrong owner, other errors, unexpected successful open, or
incomplete evidence must be reviewed. Do not read peer files or change
permissions, root, install location, package name, or Android policy to force a
pass.

## Remaining gates

Independent UID remains UNVERIFIED in both reports even with favorable
observations; no runtime authority is promoted. Cross-UID Keystore access
requires an independently signed/isolated peer and a synthetic challenge, not
just local non-exportability; that is not implemented by this diagnostic slice.
No actual API key is used. No trading permission, execution or deployment is
authorized. Device acceptance and peer Keystore verification remain separate.
