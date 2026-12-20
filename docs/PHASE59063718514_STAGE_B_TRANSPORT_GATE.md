# Stage B — transport feasibility gate (synthetic only)

Source audit: SyntheticBinderService uses Binder.getCallingUid(), a pinned Probe
certificate, synchronous bounded transactions and an expiring operator session.
The manifest only queries the Probe package. Stage A is a native-context
heuristic, not attestation. The previous abstract socket failed with EACCES.

## Decision

Prefer an Android bound service with a supported client running under the
actual Termux UID. A separately installed companion has its own UID and cannot
attest Termux merely by forwarding an intent. Do not repurpose the Probe,
use shell service calls, hidden APIs, root, shared files or localhost as
identity proof. No supported Termux client path has yet been demonstrated.

This PR adds a pure synthetic fixture comparison model and negative tests.
It does not implement an IPC endpoint, modify APKs or authorize any operation.
Even matching fixtures leave deployment BLOCKED.

## Device feasibility gate before implementation

1. Establish installed Termux package and current signing certificate from
   Android PackageManager, reviewed independently by the operator.
2. Demonstrate a supported client binding path under actual Termux UID,
   with a separate diagnostic endpoint and kernel-observed caller UID.
   Verify package-to-UID mapping, reject ambiguous shared UIDs and certificate
   changes. If this is not possible, stop and redesign.
3. Only after evidence and review, implement a separate synthetic protocol
   domain with bounded synchronous frames, no descriptors, fresh random
   session ID and nonce, replay rejection, monotonic expiry, bounded attempts,
   manual revocation and disconnect cleanup. Recheck identity each request.
4. Test wrong UID, wrong certificate, Probe, malformed frame, replay, expiry,
   stop, rearm and disconnect on device. CI is not device evidence.

No real credentials, trading, network listener, runtime restart or deployment.
