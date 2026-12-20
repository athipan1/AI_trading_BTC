# Phase 5.9.0.6.3.7.18.5 — Local synthetic communication

## Scope and security model

Gateway 0.6 implements a user-started abstract AF_UNIX stream endpoint. Probe
0.6 retains its previous offline challenge functions. Both packages remain
separate, with no INTERNET or other permission, no service/receiver/provider,
no shared UID, and no real credentials or exchange transport. Gateway declares
only the package visibility query for com.termux, resolves its installed UID
and rejects other kernel peer UIDs. Termux checks its own UID and the server's
SO_PEERCRED UID against the code displayed in the trusted Gateway UI.

Each explicit Start creates a random 128-bit endpoint/session ID and random
256-bit ephemeral HMAC key. The operator transfers the pairing code manually
to a hidden interactive terminal prompt. No key in CLI arguments, files, logs,
network, or responses. The code is hidden after the first connection and cleared
on stop/expiry; the underlying key is cleared on session teardown (best effort).
Clear the clipboard manually; do not screenshot/share the code. The clipboard,
trusted UI and all processes in the allowed Termux UID are part of the trust
boundary; this does not authenticate a specific Termux process or user. No
production API key is accepted. HMAC provides authentication/integrity, not
confidentiality; only fixed synthetic test traffic is supported.

Frames: request is 8-byte big-endian positive counter, 16-byte random nonce,
1-byte opcode, 32-byte HMAC-SHA256. Response is one fixed success byte and
32-byte HMAC-SHA256 binding the exact request body and status. Both MACs bind
session ID and direction with distinct BTC-LS6 domain labels. Only opcode 1
maps to the existing ObserverPolicy synthetic exposure allowlist. No dispatch
to trading or exchange. An invalid MAC, duplicate/older counter, unauthorized
operation, wrong UID, malformed frame, trailing data or received file descriptor
is denied. Invalid connections consume the attempt budget; authenticated
unsupported counters are consumed. No success response on denial. Session is
limited to 90 seconds using elapsedRealtime, six accepted connections, and
bounded read time and frame size. Stop or Activity destruction requests
cancellation; no auto-start or background service. OS suspension may delay
resource cleanup, but expired sessions cannot produce new authorized replies.
UI audit records only bounded fixed reason strings and the expected UID.

Android SELinux / platform policy may prohibit cross-app abstract sockets.
Do not root, change SELinux, use ADB privileges, relax permissions or switch
to a TCP listener to bypass a denial. Report UNVERIFIED if unavailable.
No claim of successful Android IPC until paired physical-device evidence.

## Build and install

Verify final main CI 4/4; use only the main versioned dual APK artifact, verify
ZIP digest, both APK checksums, versions, roles and commit provenance.
Update Gateway with its existing prototype signing key; update Probe with its
existing separate test key if desired (Probe transport not changed). Verify
matching previous certificates and distinct Gateway/Probe certificates. Do not
uninstall or rotate keys. No runtime restart or trading authority.

## Device acceptance

1. Open Gateway 0.6, verify existing self-tests. Tap Start 90-second local
   synthetic session and copy the complete BTC-LS6 code only, without sharing it.
2. Switch to Native Termux (not PRoot), run:
   python -m scripts.android_gateway_local_transport
   Paste the code at the hidden prompt. Do not pass it via shell arguments.
3. Client must report five PASS lines, including response MAC verification and
   server UID match. Return to the same Gateway instance, stop the session and
   compare the audit: SYNTHETIC_ONLY, REPLAY_DENIED, MAC_DENIED,
   OPERATION_DENIED, SYNTHETIC_ONLY in order. Empty replies alone are not proof.
   Record both reports after the pairing code is hidden. A timeout, generic
   error, unexpected reply, mismatched UID or missing audit is UNVERIFIED.
4. Verify a stopped/expired session cannot be used and start a fresh one if
   needed. Verify the attempt cap and wrong UID/oversized input by unit tests;
   separate independent-device attack-path coverage remains pending.
5. Clear clipboard, stop session. No real API key, order, signal or deployment.

Known-answer HMAC vectors are identical in Kotlin and Python tests. JVM/Python
tests verify replay, malformed frames, expiry, UID, MAC and counter handling;
APK markers and manifest guards provide static checks, not proof of the OS
transport. Phase remains BLOCKED for production; separate review of
confidentiality, process identity, production transport and credential
containment is required before real data can be used.
