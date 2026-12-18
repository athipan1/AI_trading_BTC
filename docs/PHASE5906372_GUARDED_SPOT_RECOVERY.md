# Phase 5.9.0.6.3.7.2 — Guarded Spot Position Recovery & Circuit Breaker Restoration

## Scope

Phase 5.9.0.6.3.7.1 device acceptance established that native Android
Bionic PIDFD signal-zero works and that Baseline entry 1829718, OCO list
60240, had two expired zero-fill legs. The observed Testnet price was
below the original stop. Spot Auto was stopped, Baseline halted, and
the other runtime writers were not proven offline. Those observations
are not permanent permissions.

This phase adds a deliberately narrow operator-confirmed transaction for
the default BTC/USDT Baseline Spot Testnet incident class. It reuses the
existing expired-OCO audit, market SELL broker, PositionStore accounting,
writer leases, maintenance and research gates. No real account, order,
process, configuration, trading state or research dataset is changed by
implementing or merging this code. There is no OOS sample-count prerequisite.

## Initial device acceptance (read-only)

After CI passes, merge and update the actual Native Termux checkout:

    python -m pytest tests/test_phase5906372_guarded_spot_recovery.py \
      tests/test_binance_testnet.py \
      tests/test_phase5906371_runtime_recovery.py \
      tests/test_phase590634_offline_handoff.py \
      tests/test_phase590633_writer_handoff.py \
      tests/test_phase590632_research_quiescence.py \
      tests/test_phase5906_maintenance.py \
      tests/test_phase48_research_dataset.py -rs

    bash -n scripts/btc-stack.sh
    python -m app.auto_trading.guarded_spot_recovery status
    bash scripts/btc-stack.sh maintenance-preflight

A fresh installation reports stage NONE and pending false. Status never
prints private credential/account binding or raw exchange payloads.
Maintenance diagnostics include the recovery stage and pending blocker.
An existing journal must be reviewed rather than reset.

## Safety boundary for subsequent operations

The following mutating interfaces are **not initial rollout instructions**.
Do not invoke them until the operator independently establishes the
required offline window, confirms the actual Testnet account and
strategy inventory allocation, and explicitly approves the action.

The CLI restricts mutations to recognized Native Termux. It requires
the default supported store/configuration scope, existing Trading and
Research DRAIN, an independently reviewed absolute actual research lock
path observed absent, idle research job lease and both trading market
leases, no pending offline handoff, no visible managed writer/scheduler
or conflicting tracked PID, valid historical orphan evidence, clear
validation store, flat verified Futures exchange and local state, and
ready other strategy states. No command here stops any process.
The operator must separately retire old writers, ensure no unmanaged
clients, alternate checkouts, API calls, cron or launch source can
write, and verify the actual legacy research configuration. A positive
/proc scan and local locks are not global absence proof. An operator's
explicit confirmation is an attestation of this independently established
boundary, not an automated account/exchange exclusivity guarantee.

The initial Spot evidence requires exactly one tracked Baseline OPEN
fixed-level entry, the matching finalized BUY attempt, the exact
protection-incomplete halt reason, verified expired zero-fill OCO,
net entry quantity, no conflicting exits, current ticker/bid below or
at the original stop, exact market lot sizing and notional limits.
A signed account observation requires the exact Testnet URL, UID,
canTrade, zero locked BTC, no account-wide open orders/lists and the
explicitly reviewed exact free BTC amount. The operator must review
account continuity, ownership of the tracked quantity, all transfers
and other historical activity; fungible BTC balances do not prove
inventory allocation. No historical first-breach time is fabricated.

## Transaction interface (future separately approved Testnet-only window)

    python -m app.auto_trading.guarded_spot_recovery submit \
      --entry-id <reviewed-entry-id> --list-id <reviewed-original-oco-id> \
      --accept-quantity <reviewed-exact-strategy-btc> \
      --accept-free-btc <reviewed-exact-account-free-btc> \
      --research-lock <reviewed-actual-lock-path> \
      --confirm OFFLINE_TESTNET_INVENTORY_AND_EXIT_CONFIRMED

Requires the existing trusted Testnet configuration loaded in the shell.
Placeholders must be independently reviewed fresh values; do not use
stale screenshots as approval. This action may send one actual market
SELL to Spot Testnet for the tracked lot, not the account balance.
The original halt and original position remain unchanged on submission.
Market execution is not a guaranteed fill price; the existing broker
hard cap, exact sizing and minimum-notional checks remain in force.

A private durable pending marker and journal are written before the
order call. The client ID is recovery-<entry-id>. The broker receives
that ID and refuses rounding. No automatic retry occurs, including after
a timeout, refusal or ambiguous response. A previously created journal
blocks another submit even if the exchange allows client ID reuse.
A failure after the marker but before a complete journal is fail-closed.
This version supports one reviewed incident per checkout; there is no
automatic reset/archive or second-incident workflow.

    python -m app.auto_trading.guarded_spot_recovery reconcile \
      --research-lock <reviewed-actual-lock-path> \
      --confirm OFFLINE_TESTNET_RECONCILE_CONFIRMED

Only signed GET evidence is fetched from the exchange here. It must
match the recorded account/credential binding, exact inventory delta,
client ID, order identity, FILLED status, quantity, unchanged prior
bounded order history and per-order actual fills. Quote/quantity totals,
side, fees and fill times must agree. A nonzero BTC exit fee, unknown
fee valuation, partial/unknown order, changed history, unexpected
balance movement or missing account identity blocks. A query returning
not found is not permission to send another order. The command never
retries a SELL. Existing PositionStore accounting is applied in a
private scratch store, then the planned closed row and hashes are
journaled before the local commit. The actual latest exit fill time is
used rather than an invented stop trigger timestamp. The prior and
expected new store hashes allow a narrowly supported interrupted local
commit to be recognized. If local data differs from either, block.
The recovery is tagged RECOVERY_SL_BREACH and operator_recovery.
It is retained in operational trade records/PnL but excluded from the
production research dataset projection; no existing OOS data is edited.

    python -m app.auto_trading.guarded_spot_recovery restore \
      --research-lock <reviewed-actual-lock-path> \
      --confirm OFFLINE_TESTNET_RESTORE_HALT_CONFIRMED

Separate confirmation requires the same offline boundary, fresh exact
exit evidence, unchanged reconciled local record, and the matching
original halt/state hash. The state restoration is journaled before
saving; the original finalized BUY attempt and processed candle are
preserved. Only the incident halt is reset; prior halt evidence remains
in the private journal. Once the expected restored state is durable,
the pending marker is removed. Both gates remain DRAIN. No auto start,
resume, notification or full-stack handoff is performed. Startup remains
a distinct lifecycle task subject to the existing guarded handoff; the
old captured legacy references may require a fresh reviewed migration
plan. This change does not loosen those requirements.

## Stages and failure behavior

NONE -> SUBMITTING -> ACK_OBSERVED -> COMMIT_READY -> RECONCILED
-> RESTORING -> RESTORED. ACK_OBSERVED may be skipped when exchange
acceptance is established after a transport failure.

While the marker exists, upgraded Spot writer leases, both gate resume
operations and native/offline start are fenced. The Research job
admission gate is also fenced. Older already-loaded code or external
clients cannot be fenced retroactively. The independent offline
boundary is mandatory. Never delete the marker, journal, original
position, attempt or lock files to recover from an uncertain result.
Do not use btc-start/btc-restart or raw SELL/OCO as a workaround.

Tests use simulated transport, not actual order submissions or signals.
CI and actual device acceptance must precede any operational migration.
The full production recovery, safe legacy shutdown, guarded runtime
startup and post-start acceptance remain separate operator-reviewed
tasks.
