# Phase 5.8.0 — Shadow Engine Foundation

Research-only. Candidate V2 is a deterministic rule-based filter, not a trained
model. Compare canonical Triple EMA Long/Short reference signals with the
existing Candidate V2 adapter on the same 300 closed Binance Spot H1 candles.
This is NOT a tap of actual production decisions, not a fill simulator, not
Phase 5.7.7 replay parity (the indicator history is a rolling fixed window),
and not a new OOS or promotion experiment. No broker keys, orders, position
store, capital ledger or production integration. EXIT is a raw strategy signal,
not a position-aware exit. Indicative risk reuses RiskEngine defaults with a
fixed 10,000 USDT reference equity, separate from actual capital or Phase 5.7.7.
It does not model costs, portfolio risk, fills or realized PnL.

## Safe to run after CI and merge

```bash
cd ~/AI_trading_BTC
PYTHONPATH=. pytest -q tests/test_phase580_shadow.py
PYTHONPATH=. python scripts/run_phase580_shadow.py demo
PYTHONPATH=. python scripts/run_phase580_shadow.py status
```

Demo uses synthetic in-memory candles, writes no journal and makes no network
request. It is not evidence. Status is read-only and should be LOCKED while
Phase 5.7.8 is WAITING. Do not authorize or start a watcher now.

## Future official observation (after gate eligibility and human review only)

A successful Phase 5.7.8 result is necessary but not sufficient. After reviewing
the fixed-horizon report, a human operator may explicitly authorize observation
using the CLI `authorize --acknowledge AUTHORIZE_SHADOW_OBSERVATION_ONLY`.
It creates an exclusive separate SQLite file, binds the exact gate report,
registration/experiment, policy, code and environment. Never delete it to
re-authorize or reset. No automatic promotion. The official collector checks
the gate before market access and again before writing; an ineligible or changed
gate fails closed. Only then can `once` or `watch` observe the latest completed H1
window. The first eligible candle opens strictly after authorization. Journal
timestamps use actual collection time; no retrospective backfill masquerading
as a live decision. Missed hours remain gaps and are counted. Only one record
per hour with two strategy comparisons. Hash chain, immutable triggers and
SQLite transactions protect accidental changes, not malicious rollback; backups
and independent anchors are needed. A clock or host under operator control is
not trusted external timestamp attestation. If interrupted authorization leaves
an invalid file, preserve it for explicit recovery. No automatic migration.

Agreement and entry acceptance are not performance measures. HOLD/EXIT rows
do not inflate the entry acceptance rate. Later phases may add explainability,
actual production decision telemetry, counterfactual outcomes, reliability
and separately frozen ML candidates. No trading authority in any Phase 5.8.0 mode.

Hermes3D exposes a read-only shadow section through existing /research/operations.
No activation button or execution endpoint. The current collector, gate,
registration and all frozen Phase 5.7.7 source files remain unchanged.
