# Stage B.2 — signer trust and supported transport research

Device evidence (2026-12-20): Android SDK 36, Termux UID 10400, Gateway 10453, Probe 10454. Gateway 0.10 reports CANDIDATE; native preflight agrees. Observed signer SHA-256: 738f0a30a04d3c8a1be304af18d0779bcf3ea88fb60808f657a3521861c2ebf9. This is observation, not a trust pin.

## Independent trust gate

Upstream https://github.com/termux/termux-app/blob/master/README.md documents different distribution keys and a publicly shared GitHub test key (SHA-256 b6da01480eefd5fbf2cd3771b8d1021ec791304bdd6c4bf41d3faabad48ee5e1). The observed signer differs. Reject the public test key for authentication even if it matches an official download. Do not infer F-Droid or Play origin from a mismatch. Identify installed version and installer via termux-info and Android package metadata; installer metadata is only a hint. Obtain the exact distribution's APK from its official channel independently, verify its signature with apksigner verify --verbose --print-certs, compare package, version and full current signer digest. Review publisher key control and provenance independently. No auto-pinning, no installation or migration required. Unknown or ambiguous origin stays BLOCKED.

## Supported transport

Android documents Context.bindService with explicit Intent and ServiceConnection in an Android application component: https://developer.android.com/develop/background-work/services/bound-services . This is not evidence that a native Termux Python process has a supported application Context or a service handle. A separately signed companion or Probe has its own UID; forwarding a request cannot attest the original Termux UID. A same-UID plugin is not an acceptable shortcut: shared UID ambiguity violates the current gate, and a publicly shared signing key is not trust. A Termux upstream application-component integration could be investigated with publisher cooperation, but is not implemented or demonstrated. Do not use hidden APIs, shell service call, root, SELinux changes, shared files or localhost as Binder identity evidence.

## Acceptance and stop conditions

Keep private diagnostic service non-exported, existing Probe gate unchanged, no new permissions, no credentials, no trading or network runtime changes. Before any external endpoint design, independently verify signer trust and a supported client acquisition path; require explicit review. Future synthetic device tests must observe Binder.getCallingUid in a real remote transaction, resolve current signer and unambiguous package mapping, reject wrong UID, wrong signer, shared UID, replay, malformed/oversized frames and expired sessions. Private service must remain inaccessible externally. Do not report reachability from a same-process call or Probe. Until demonstrated, binder_identity UNVERIFIED, termux_integration UNVERIFIED, deployment BLOCKED. Stage B.3 HOLD.

This research-only change does not claim runtime verification or authorize a new APK.
