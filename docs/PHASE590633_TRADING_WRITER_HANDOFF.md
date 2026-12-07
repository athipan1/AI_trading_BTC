# Phase 5.9.0.6.3.3 — Trading Writer Exclusivity & Legacy Runtime Handoff

## Scope

Adds cooperative writer serialization and read-only legacy handoff evidence.
This is a prerequisite to a safe lifecycle transaction, NOT an implementation
of full-stack restart or permission to stop a service.

## Writer protocol

New cooperating runners use private, checkout-local kernel locks under
state/trading-writers. Each automatic engine and the Spot monitor holds its
own singleton lease for the whole invocation. A second live PID in the
corresponding native PID file also blocks startup, even if it predates the
lease. A missing PID file is not proof that no other process exists.

The Spot market lease serializes a complete iteration (including both Spot
strategies, fills and reconciliation) against the Spot monitor, manual Spot
order/protection/reconciliation/quarantine commands and validation API
mutations. Futures uses a separate market lease. Locks are released before
the watch interval sleep. A refused watch iteration is logged and retried;
a refused one-shot invocation exits without running that iteration.

Manual Spot place_order (including untracked SELL) and Phase 4.1 validation
entry require NORMAL under the existing Trading Gate as well as the writer
lease. Lock order is writer then entry. The existing confirmed validation
exit/sample, protective OCO and reconciliation remain callable during DRAIN,
subject to the writer lease. Read-only audit/status routes are not made
entry-gated. The existing reconciliation dry-run is fenced too because it
may temporarily write then restore the store. No order sizes, exit rules,
strategy logic, accounting or OOS policies are changed.

The locks coordinate participating code in the same checkout/state mount.
They are not an exchange lock, and they cannot prevent writes from legacy
in-memory processes, other checkouts, direct service invocation, arbitrary
custom overlapping store paths or external clients. Do not delete or replace
a lock or its directory while a participant may be running. Contention or
an unsafe lock can defer an entire engine iteration, including software
exit management. Verify actual lock availability, transaction latency and
exit behavior before deploying; do not use manual commands to compete with
the currently running legacy engine. No rollout is performed by this PR.

## Handoff observations

The existing maintenance-inspect and maintenance-preflight commands include
legacy_handoff, which reports tracked native process identity (PID and
start time) and matching singleton owner evidence. Owner evidence is
best-effort and bound to the PID/start and current lock inode; a held lease
does not attest every writer or establish exclusive exchange access.

Initial credential comparisons return MATCH, MISMATCH or UNVERIFIED for the
expected market's API key and secret, using the current shell and the tracked
process initial environment. No key, secret, fingerprint or UID is emitted.
This is not proof of effective broker configuration, account continuity or
exchange account identity. The validation store observation is explicitly
limited to the default validation store and does not prove the API is disabled
or that a custom store is empty.

Full maintenance-preflight also obtains a separate fresh signed GET Spot
account observation reporting BTC free and locked quantities. This is
operator-terminal output, not a dashboard projection. Free BTC is not
automatically classified as dust, and no liquidation is performed. The
existing inventory blocker remains intact. As with all other preflight
checks, separate observations are not an atomic exchange snapshot.

```bash
cd ~/AI_trading_BTC
bash scripts/btc-stack.sh maintenance-inspect
bash scripts/btc-stack.sh maintenance-preflight
```

The local-only reference command can compare a previously captured PID and
start time (same host/boot) with a later observation:

```bash
python -m app.auto_trading.legacy_handoff reference --pid <observed-pid> --start <observed-start>
```

Replace placeholders with the earlier observed values. This command does
not send a terminating signal. A reused or absent PID is an observation,
not a proof that all writers or children terminated. Missing/inaccessible
proc data is never used as proof of termination. Exit 1 is expected for
inspection/preflight/reference because restart authorization remains false.

## Validation

```bash
python -m pytest tests/test_phase590633_writer_handoff.py \
  tests/test_phase59063_guarded_update.py \
  tests/test_phase590632_research_quiescence.py \
  tests/test_phase5906_maintenance.py \
  tests/test_phase41_validation_trade.py -rs
```

Tests cover real cross-process contention, independent market scopes,
unsafe lock files, duplicate native PID checks, owner evidence, validation
entry/exit admission, credential comparison and inventory GET-only behavior.
CI and actual Termux acceptance are required. No live orders, pause,
shutdown, restart, deployment or state mutation were performed by this PR.

## Remaining handoff work

Native restart stays blocked. The current legacy processes do not adopt
new leases simply because the checkout was updated. Observed idle research
leases do not attest old or unmanaged research writers. A subsequent
lifecycle transaction must establish a safe boundary for legacy process
termination, prove actual writer/credential scope, recheck local and exchange
state with admission fenced, start the upgraded processes in DRAIN and verify
recovery. Do not bypass the restart guard with legacy stop/start. Docker
lifecycle and automatic rollback are out of scope.
