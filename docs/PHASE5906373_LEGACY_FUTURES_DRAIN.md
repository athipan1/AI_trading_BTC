# Phase 5.9.0.6.3.7.3 — Legacy Futures Drain (evidence stage)

The existing Futures engine already gates entry separately from exit. A running
legacy interpreter cannot be upgraded by changing its source files. This stage
adds read-only evidence, not a live entry suppression or process stop mechanism.

After CI and merge, use Native Termux with the existing trusted Testnet
environment loaded:

    python -m pytest tests/test_phase5906373_legacy_futures_drain.py -rs
    bash scripts/btc-stack.sh maintenance-preflight

The report includes futures_drain. The standalone inspect command is
python -m app.auto_trading.legacy_futures_drain inspect; its exit code is
intentionally nonzero. Only signed GET exchange requests are used.

ACTIVE_SHORT_OBSERVED means local short quantity matches exchange exposure and
local software levels exist; it does not establish working exchange protection
or a healthy exit loop. Keep the existing exit monitor running. FLAT_OBSERVED
requires no open orders and reconciled closed local rows, but is not a stop
permit: the old engine could enter again. BLOCKED requires review.

Repeated observations detect some concurrent changes, not atomic snapshots.
No account continuity or global writer absence is proven. Do not kill, restart,
revoke credentials, or manually close positions based on this report. A separate
cooperative entry fence or independently established offline boundary is needed
before safe handoff. No strategy, OOS, position or accounting writes are added.
