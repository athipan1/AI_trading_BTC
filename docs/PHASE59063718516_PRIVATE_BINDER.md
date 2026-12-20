# Gateway 0.13 private Binder negative test

Android component binding reference: https://developer.android.com/develop/background-work/services/bound-services
The Probe checks pinned package identities, distinct UID and certificate, and private service metadata before attempting an explicit bind. No transaction is sent to the private service.
SecurityException with unchanged peer identity is denial evidence, not full Termux attestation. False return or generic exception is inconclusive. Any accepted bind or callback providing a binder or null binding is a failure. Cleanup is reported separately; unconfirmed cleanup is not a pass.
Run on device with synthetic Binder stopped. Press Test private Binder isolation in Probe and capture the result. Repeat after app restart. Do not arm the synthetic Binder for this test.
Existing private service transaction checks and manifests remain unchanged. Static regression checks are not runtime malformed transaction tests; those remain pending.
No permissions, trust grants, external diagnostic endpoint or live trading. Native Termux transport remains unverified.
