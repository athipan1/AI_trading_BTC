# Phase 5.9.0.6.3.7.17 — Isolated execution gateway foundation

The one-shot stdin/stdout protocol accepts exactly {"operation":"exposure"}.
It reuses the existing demo-only account_exposure contract and returns counts,
not raw exchange data. All other operations are denied before transport.
Broker errors are redacted. Mixed trading credential environments are rejected.

This is a protocol foundation, not a deployed isolation boundary. No listener,
Hermes integration, credential migration or process termination is enabled.
Native Termux and PRoot sharing an Android UID cannot enforce secret isolation.
Deploy the credential service under a separate OS principal or dedicated host,
with a trusted launcher, restricted client access, immutable service code and
network controls. Verify that clients cannot read service files, environment,
process memory or bypass the gateway. Do not expose a shell to clients.
A separate deployment and adversarial acceptance test are required.
The observer credential may still trade at the exchange; the gateway does not
revoke legacy keys or establish account identity or exclusive ownership.
Keep DRAIN and existing retirement gates. Do not restart or revoke keys based
on this module. Existing trading and research state is unchanged.

Offline tests: python -m pytest tests/test_phase59063717_futures_gateway.py
The service protocol is EOF-delimited and intended for a trusted supervisor
with request timeout and concurrency limits; do not expose stdin directly
to untrusted network clients.
