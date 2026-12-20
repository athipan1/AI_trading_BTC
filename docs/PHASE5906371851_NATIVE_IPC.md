# Phase 5.9.0.6.3.7.18.5.1 — Android native Binder prototype

## Scope and prior evidence

PR #181 (0.6) built and installed successfully, but Native Termux got EACCES
(13) at client.connect() on the physical device after pairing-format and
UID checks. The exact SELinux rule was not established. Do not weaken Android
security or retry through root, shell/ADB privileges or a TCP listener.
Gateway 0.7 removes the Unix socket start UI; historical code/tests remain
for the regression record, not a fallback transport.

0.7 proves a narrower architectural prerequisite: native Security Probe
(its own package, UID and certificate) to Gateway via Android Binder. It
does **not** provide a Termux Python-to-Binder bridge. The client in this
phase is the existing Probe APK, not Termux. The next slice must establish
a supported, explicitly authorized Termux-facing interface and independently
verify caller identity. Do not invoke hidden Binder APIs or treat shell
identity as Termux identity. No real credentials, order, exchange or network.

## Threat model and implementation

Gateway exposes one explicitly named bound service without intent filters,
receiver, provider, shared UID or INTERNET permission. The app resolves the
installed Probe package and its single current signer SHA-256, and the operator
must compare the full fingerprint against the verified local Probe APK and
explicitly approve it. This creates a temporary in-memory pin (package, UID,
certificate); no TOFU persistence. Probe likewise verifies Gateway against
the separately verified APK fingerprint before explicit-component binding.
Both require distinct certificates and UIDs and no other visible packages for
the peer UID. PackageManager visibility is scoped to the other package.

An exported service is necessary for these separately signed apps, so Android
may allow an untrusted app to obtain the service handle. No platform signature
permission is assumed. The service does not trust onBind or a caller-supplied
identity. Every supported synchronous transaction captures Binder.getCallingUid()
and revalidates the pinned package and certificate. Unarmed, wrong identity,
wrong code/descriptor, one-way, oversized or FD-containing input is denied.
The only permitted input is an empty handshake or a fixed bounded synthetic
frame represented as 57 byte-valued Parcel ints. Responses contain only an
ephemeral 16-byte session ID plus 32-byte HMAC key on the first approved
handshake, or a 33-byte authenticated synthetic status. No credential access.

The session uses a new BTC-BI7 domain, expires at 90 seconds on elapsedRealtime,
permits one handshake and at most six authenticated-peer frame attempts, and
reuses the ObserverPolicy allowlist, HMAC response binding and monotonic replay
counter. Unauthorized callers cannot receive the key. The in-memory key is
cleared best effort on teardown; platform Parcel copies may be transiently
retained. No pairing key is displayed/copied or logged. UI audit is fixed
reason strings and UIDs only. Stop, expiry, Activity destruction or service
destruction revokes the session. Client generation checks prevent stale
callbacks from issuing further requests; a blocking Binder call cannot be
forcibly interrupted by UI timeout. Binder OS identity and operator pinning
are trust assumptions, not hardware attestation; denial of service by other
apps and malicious OS defense are outside the demonstrated scope.

## Main build and paired device acceptance

1. Require main CI 4/4, verify final artifact ZIP and both APK checksums,
   commit provenance, versionCode 7, versionName 0.7-prototype and packages.
   Use existing independent Gateway/Probe signing keys and match previous
   certificate digests. Do not uninstall or replace keys.
2. On Native Termux run apksigner verify --verbose --print-certs on both
   signed APKs. Record only public SHA-256 signer fingerprints and distinct
   UIDs from apps. No signing password/key is shared. Install both updates.
3. With Gateway unarmed, use Probe Review Gateway certificate and test Binder,
   compare full public fingerprint, confirm. Expect HANDSHAKE_DENIED; any
   accepted request is failure. If binding itself fails, report UNVERIFIED.
4. Open Gateway, Review Probe certificate and arm Binder, compare full Probe
   certificate against locally verified APK, confirm. Within 90 seconds
   switch to Probe, review Gateway certificate and confirm. Do not rotate,
   close Gateway or reuse stale evidence. Expect client five PASS lines.
5. Return to Gateway and tap Refresh Binder audit. Require the handshake
   UID_CERT_APPROVED followed by SYNTHETIC_ONLY, REPLAY_DENIED, MAC_DENIED,
   OPERATION_DENIED, SYNTHETIC_ONLY, in order. Empty responses alone are not
   proof. Verify Gateway UID and Probe UID distinct from Termux UID.
6. Stop Binder session, try Probe again without arming: HANDSHAKE_DENIED.
   Record both app reports. Repeat after expiry if needed. Wrong UID,
   certificate and arbitrary Parcel tests on an independent device harness
   remain pending; host tests are static/protocol regression only.
7. Keep Deployment BLOCKED, Termux integration UNVERIFIED and all trading
   authority flags false. No runtime restart or production credential move.

The existing CI job names are retained; the merged manifest inspection now
allows exactly the single named Gateway service (Probe remains launcher-only)
and rejects unexpected components, shared UID, permissions or debuggability.
Both APK roles require v7 Binder report markers. Unit tests cover the new
domain-separated known-answer HMAC, UID/replay/MAC/operation/expiry and old
domain rejection. These tests cannot substitute for physical Android evidence.
