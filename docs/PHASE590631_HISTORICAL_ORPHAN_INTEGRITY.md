# Phase 5.9.0.6.3.1 — Historical Orphan Integrity & Research Verification

## Purpose

Extend the Phase 5.9.0.6.3 native maintenance preflight without changing
PositionStore, fill reconciliation, accounting, strategy, order execution,
OOS evidence, scheduler behavior or maintenance mode.

Previously every ORPHANED row blocked the orphan integrity check, even if
the existing SpotOrphanAuditService had quarantined it in accordance with
the historical recovery contract. Historical quarantine is not a CLOSED
trade, a realized PnL, or proof of present account exposure.

## Historical classification

For the default native stores the bounded read-only inspector reports
readable, historical_quarantined, unverified_orphans, invalid_rows and
fixed reason_counts per store. It never returns order IDs, amounts, raw
audit payloads, error strings or file paths beyond the fixed store names.

Only supported BTC/USDT Spot buy records for baseline/fixed_tp_sl and
triple_ema/close_below_ema50 can qualify as historical quarantine. The
checks follow the existing SpotOrphanAuditService and PositionStore
contracts:

- ORPHANED / EXCHANGE_HISTORY_LOST; valid entry identity, positive entry
  price and quantity, quarantine marker and chronological UTC evidence.
- No recorded exit, close time, fill or realized PnL; missing mandatory
  null fields also block. No synthetic close or backfill.
- Matching historical order ID, symbol, exchange and exit mode in the
  saved evidence. Entry order NOT_FOUND, absent fills and zero entry and
  protective lineage counts. Required audit booleans must be literal true.
- Triple EMA additionally requires triggered status, reconciled historical
  entry fill, empty symbol history and open orders, historical ready
  strategy states and matching finalized BUY, and recorded explicit
  operator confirmation of account discontinuity (not proof of reset).
  The older fixed TP/SL baseline contract did not require that flag.
- Missing, inconsistent, duplicate orphan IDs or unsupported Futures
  orphan records remain blocked. Unreadable, oversized, symlinked or
  structurally invalid position stores also remain blocked.

This is local evidence consistency, not cryptographic authenticity, proof
of a Testnet reset, confirmation of the original audit, or current account
identity. No lookup of current exchange order history is performed by this
inspector. Historical rows remain ORPHANED and excluded by existing
accounting/research semantics. Even orphaned_clear=true does not establish
flat exposure, local state clear, or readiness to restart. All other existing
preflight blockers remain independent.

## Research diagnostics

The existing scheduler identity and runner lock check now reports a
fixed status/reason pair, distinguishing configuration unavailable or
scope mismatch, invalid/unavailable lock path, scheduler identity failure,
missing/denied/unreadable/malformed Linux children interface, visible
child, existing runner lock, and observed idle. A visible directory lock
is treated as active or stale; it is never removed. On kernels without a
readable children interface, absence of a lock is not proof of idle.
No weaker ps/log-based fallback authorizes a restart.

The shell wrapper reads the same trusted daily runner configuration and
reports fixed config issue codes instead of raw errors. It still loads the
usual .env, even for inspection. This is not a configuration parser for
untrusted shell files. An idle observation is point-in-time only; it does
not prevent new jobs or attest scheduler quiescence.

## Termux checks after merge

```bash
cd ~/AI_trading_BTC
python -m pytest tests/test_spot_orphan_recovery.py tests/test_phase59063_guarded_update.py -rs
bash -n scripts/btc-stack.sh
bash scripts/btc-stack.sh maintenance-inspect
bash scripts/btc-stack.sh maintenance-preflight
```

maintenance-inspect reads only local stores, scheduler/lock information
and trusted configuration; it does not invoke Binance probes. The
preflight additionally retains all six existing signed GET probes and
the runtime adoption check. Both return exit code 1 by design because
restart authorization remains false. Inspect the position_integrity and
research_diagnostics objects. On real Termux the classification of the
two historical records depends on their actual saved fields, not their
IDs or their ORPHANED label. No special IDs are allowlisted.

No dashboard/API changes, lifecycle signals, new scheduler admission
mechanism, restart execution or deployment are part of this phase.
Native full restart remains blocked; do not use legacy stop/start to
bypass it. Docker remains out of scope. GitHub CI and Termux acceptance
are required before considering the subsequent safe lifecycle handoff.
