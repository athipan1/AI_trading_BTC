# Phase 5.9.0.6.3.7.16 — Operator permission workflow

This is an evidence-only transaction, not an authorization to revoke a key.
Reuse the existing capture, retirement intent, observer bootstrap and DRAIN gate.
Prepare requires a fresh bootstrap, matching identities, distinct credentials,
explicit operator confirmation and repeated account-wide flat observations.

Review the Demo API management interface for account identity, observer permissions,
legacy key permissions and any other writers. Do not submit a test order.
If these facts cannot be established, stop the workflow without changing keys.
Do not revoke credentials while exposure exists or while safe external fencing
cannot be established. This module does not establish that boundary.

After an independently authorized operator change, report can record the claim
and repeat observer-only exposure checks. Retain the old credential locally for
binding checks; do not replace the configured legacy key. Report does not prove
revocation, read-only permissions, same account, or exclusive ownership.
No POST, DELETE, process signals, launch, or resume are performed.

Commands (only after the relevant facts have actually been reviewed):
- python -m app.auto_trading.futures_permission prepare --confirm I_REVIEWED_DEMO_ACCOUNT_AND_PERMISSIONS
- python -m app.auto_trading.futures_permission review
- python -m app.auto_trading.futures_permission report --confirm I_REPORT_LEGACY_CREDENTIAL_CHANGE

All commands exit nonzero because authority remains unverified. The private
journal contains bindings, timestamps and stage, not raw credentials.
No automatic reset or overwrite of an existing preparation is supported.
Existing retirement and handoff gates remain unchanged. A changed or expired
capture can block further review; do not delete evidence to bypass the gate.
