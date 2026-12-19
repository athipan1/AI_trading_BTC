# Futures retirement preparation

Run python -m app.auto_trading.futures_retirement renew to renew the existing
capture only for the same boot, credential and live process identity with fresh
flat observations in DRAIN. The original timestamp is preserved.
Run python -m app.auto_trading.futures_retirement review to open and close a
PIDFD after the isolated capability probe and repeat identity/flat checks.
Both commands intentionally exit 1. No legacy process signals, order mutations,
credential changes or launches. The PIDFD probe signals only its own child
with signal zero. External fence verification is not implemented: no trusted
exchange permission evidence or account identity proof is available here.
Do not revoke credentials or retire a writer on the basis of these observations.
The existing handoff journal is renewed atomically; no new retirement transaction
or stop authorization is introduced. Spot and research remain untouched.
