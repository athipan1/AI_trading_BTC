# Phase 5.9.0.6 — Safe Maintenance & Drain Mode

## Scope and deployment boundary

The two existing automated runners share a persistent, operator-only entry
interlock at `state/maintenance` in their checkout (both Spot strategies and
Futures Short). It does not change the strategy, signal, risk, sizing, order
protocol, protection or reconciliation algorithms. No Research, OOS,
Promotion Gate, Hermes model tool or Office control permissions are added.

This is the entry-drain foundation, not an unattended updater. No command
stops processes, cancels orders, closes positions, reloads code, edits .env,
or resumes automatically. Existing full-stack restart commands are unchanged
and are NOT protected by this advisory status. Do not use them while an
unprotected position or unresolved order exists.

Old processes do not know about this gate. The first deployment still
requires the existing safe maintenance window and independent exchange
verification; a git pull or enabling a file cannot drain older binaries.

## Operator commands (native host, repository root)

After CI, merge, and before the first safe reload, explicitly initialize DRAIN:

```sh
python -m app.auto_trading.maintenance enable
python -m app.auto_trading.maintenance status
```

Require mode=DRAIN. This persists across restarts. A new runner without a
valid initialized gate blocks new entries (UNAVAILABLE), but existing exit
paths still execute. This is an intentional fail-closed deployment change,
not an opt-out/default NORMAL migration. For the shared state mount in Docker,
the same gate also applies to these runners; validate ownership and locking
on that deployment separately before resuming. Do not run multiple checkouts,
mixed UID writers or old/new runner versions against the same account.

Only one cooperating entry transaction can hold the exclusive flock. The gate
is checked at the last entry boundary before begin_order_attempt and remains
locked through exchange submission, the existing position/state writes and
notification handling. Enable/resume use the same stable lock and return BUSY
rather than waiting behind a network operation. A successful DRAIN is not
retroactive: a previously admitted order may already have filled. If BUSY,
inspect status and retry the requested transition; do not assume it took effect.
Never delete or replace entry.lock or the maintenance directory while
producers run. No automatic lock repair or forced unlocking.

In DRAIN, the blocked signal produces MAINTENANCE_ENTRY_BLOCKED and marks
that candle processed without opening an order attempt; it is not queued
for replay. BUSY/UNAVAILABLE block submission without consuming the candle.
All existing TP, SL, EMA exits, risk monitoring and reconciliation paths
continue as before, including their existing fail-closed halt rules.
This interlock covers only the two automatic runner entry paths (three
strategies), not manual orders, separate clients or external exchange orders.
Operator-only means local trusted-host operation; same-UID hostile code is
not an isolated security principal. No secrets are read by the gate CLI.

## Local status is not permission to restart

The status command reads both default PositionStores and all three actual
attempt files (baseline, triple-ema, futures-short), without mutating them.
Missing, malformed, halted, unresolved, uncertain or unconfirmed closed
reconciliation data never counts as locally clear. The report is a
non-atomic observation, not a proof of the latest exchange account state.
Even when local_state_clear is true the report explicitly sets
exchange_verified=false and restart_authorized=false. It does not verify
running code adoption, process identity, external/manual orders, exchange
positions, funding, protection status, duplicate writers, alternative store
paths or Research jobs. Verify these independently using the established
operator procedures. A closed orphan is not exchange evidence.

Safe sequence after all running producers have adopted this code:

1. Enable DRAIN and confirm status (no BUSY or UNAVAILABLE).
2. Keep both engines and all monitors running; allow strategy exits.
3. Confirm all local stores, actual Binance Testnet positions/open orders,
   reconciliation, duplicate writers and research scheduler state.
4. Only during a verified safe window perform an operator-reviewed update
   using existing lifecycle commands. DRAIN stays enabled across reload.
5. Verify health, reconciliation, config and notification delivery.
6. When explicitly ready to allow entries, run:

```sh
python -m app.auto_trading.maintenance resume --confirm RESUME_AUTO_ENTRIES
python -m app.auto_trading.maintenance status
```

Require mode=NORMAL. Resume is a separate deliberate operator action, not
an automated safety certification; it does not clear existing circuit
breakers or uncertain orders.

## Regression and acceptance

```sh
python -m pytest tests/test_phase5906_maintenance.py tests/test_auto_trading.py tests/test_futures_short_min_notional.py -rs
```

Test missing/malformed/private-file state, lock contention, mode persistence,
Spot/Futures entry blocking, explicit resume and preserved exits. Actual
Termux flock, file ownership, state layout and safe first deployment remain
required. Do not submit an order solely to exercise this feature.

### Android hardlink fixture compatibility (5.9.0.6.1)

Native Android Python may lack os.link (Path.hardlink_to raises
UnsupportedOperation). The real hardlink fixture skips only when the
primitive is absent, unimplemented, or reports ENOSYS/EOPNOTSUPP.
Linux CI retains the real hardlink fixture. Four portable tests exercise
the unchanged production st_nlink guard on both mode and entry.lock,
with zero and multiple links, even on hosts unable to create hardlinks.
Other errors still fail the test. Expect no failures; on the observed
Termux build one native hardlink case may skip. This is a test-only
compatibility correction, not a relaxation of the maintenance interlock.
