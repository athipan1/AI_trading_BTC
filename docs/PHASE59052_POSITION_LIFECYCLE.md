# Phase 5.9.0.5.2 — Position Lifecycle & Reconciliation Fix

Observed on native Termux: 250 occurrences of cannot update stop_loss for a
non-open position in the last 1000 log lines. The legacy Spot level monitor
changed a Triple EMA close-based position to SL_HIT on a live price. The
engine then attempted to update its stop reference, which requires OPEN.
SL_HIT is not proof of an executed SELL.

## Ownership and fail-closed behavior

- Spot monitor only mutates explicitly standalone software_tp_sl positions.
  Fixed exchange-protected, dynamic EMA and unknown exit modes are skipped,
  including old pending level-hit notifications. No live-price SL event is
  synthesized for dynamic strategies. Their existing candle-close exit rule
  and execution notifications remain with the engine.
- An unresolved legacy TP_HIT/SL_HIT in the dynamic engine returns
  POSITION_RECONCILIATION_REQUIRED before candle fetch or order submission.
  It does not consume a candle, alter the position, or set the global halt.
  The baseline strategy remains independent. Repeated checks cannot BUY or
  SELL this legacy record. This is a block, not a repaired exchange position.
- Repeated same-state level hits are idempotent; invalid or non-open
  transitions are rejected. No change to baseline protection or Futures.
  This is not a general interprocess transaction lock for the JSON store.

## Read-only recovery evidence

After merge, with the trusted local checkout:
```sh
cd ~/AI_trading_BTC
python -m pytest tests/test_monitor_alerts.py tests/test_auto_trading.py \
  tests/test_position_store.py tests/test_phase59052_lifecycle_audit.py -rs
(
  set -a
  source .env
  set +a
  python -m scripts.audit_spot_dynamic_lifecycle
)
```

The audit reuses SpotOrphanAuditService GET-only entry order, entry fills,
recent order history, protective lineage and account snapshots. It never
applies quarantine and does not widen the existing fixed-only eligibility
rule. Missing history can indicate Testnet reset or retention; neither it
nor total BTC balance proves that a specific strategy lot remains or was
sold. A filled entry alone does not prove an unsold position. No automatic
reopen, SELL, CLOSED, ORPHANED, or PnL reconstruction is authorized.
A separate reviewed recovery must establish exact entry/exit attribution
or independently verify exchange-history discontinuity before a guarded
operator mutation. Existing dynamic records remain blocked until resolved.

## Deployment and cutover

No restart or state mutation is performed by this PR. Do not use a global
btc-restart while the Futures short is open and dependent on the running
engine. Audit first and plan an isolated Spot-only reload with the operator,
checking baseline protection, pending attempts, process identity and no
duplicate writers. Both old Spot monitor and old Spot engine must be
replaced; updating the checkout alone does not change loaded Python code.
The old monitor must not run alongside the new lifecycle. Keep original
state, trade history, research, notification credentials and OOS intact.
Verify the new event, absence of repeated stop update errors and no order
submission for the legacy record before attempting recovery. Notification
cutover remains pending until actual exchange reconciliation and safe
runtime reload. CI uses fakes; native Termux and exchange audit are required.

## CI acceptance gate

Require successful Python/Ruff and Hermes3D build jobs from CI, plus the
Hermes Agent Bridge job, for the exact latest PR head before merging.
GitHub's Ready to merge indicator only establishes mergeability; an absent
check run is not a passing check. Inspect Actions for that head SHA and
keep the PR open if the workflows have not started or any job fails.
Do not change workflow permissions or skip security tests to unblock CI.
