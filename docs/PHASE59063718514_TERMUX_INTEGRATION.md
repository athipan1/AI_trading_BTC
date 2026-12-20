# Termux secure integration — stage A

Synthetic only. Deployment BLOCKED. No changes to APKs, runtime, credentials or trading.

Current Binder gate pins the independently signed Probe and verifies kernel caller UID and current certificate before parsing. Python cannot be assumed to have an Android application Context or a supported Binder binding. The retired abstract Unix socket failed with EACCES on the target device.

Run from native Termux, not PRoot:
```
python -m scripts.termux_gateway_preflight
```
CANDIDATE is a heuristic, not identity attestation. Environment and executable paths can be spoofed. No authorization is derived from this output.

Stage B design: evaluate an Android companion with an explicitly reviewed Termux package and signing certificate, using a platform-supported authenticated IPC boundary. The companion must verify actual kernel caller identity, not a claimed UID, and bind each request to a fresh operator-approved session. Do not use exported intent extras, clipboard, shared files, localhost or a shell UID as proof of identity. Do not reuse the Probe's authority. If no supported authenticated transport is demonstrated, remain BLOCKED.

Before implementing the bridge, establish native process identity, package/certificate visibility and a viable transport on the target device. Then implement a separate synthetic-only domain, bounded frames, nonce/replay checks, monotonic expiry, revocation, independent signing and audit. Test wrong UID/certificate, malformed frames, replay, expiry, stop, rearm and disconnect on device. CI alone is not runtime acceptance.
