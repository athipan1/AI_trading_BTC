# Phase 5.8.1 — Decision Explainability

Read-only derived trace of Phase 5.8.0 decisions. Frozen Candidate V2 and
RiskEngine remain authoritative. No new model, optimization, orders, permission
or journal writes.

Entry signals show seven predicates (regime, trend strength, volume ratio,
ATR fraction, RSI, EMA20 and EMA50 slopes) with observed value, operator,
threshold and PASS/FAIL/MISSING. The conjunction is checked against
EntryQualityPolicy.passes and the recorded action. Indicative risk is
validated using the original risk settings. A mismatch is INVALID.
HOLD and EXIT retain original reasons; entry checks and risk are
NOT_APPLICABLE. EXIT is not evidence of a position or fill. Confidence
is the original strategy score, not a probability of profit. Risk may
pass without fixed TP under existing rules. ATR 0.02 means 2%.

The additive shadow_explainability API projection uses only the latest
validated shadow snapshot and frozen policy. No duplication or alteration
of evidence or authorization pins. STALE source remains visible. No
explanation while LOCKED or without a decision. Source digest is not
external authentication. This is not ML attribution.

## Termux after merge

```bash
cd ~/AI_trading_BTC
git pull --ff-only
PYTHONPATH=. pytest -q tests/test_phase581_explainability.py tests/test_phase580_shadow.py
PYTHONPATH=. python scripts/run_phase581_explainability.py demo
PYTHONPATH=. python scripts/run_phase581_explainability.py status
```

Demo uses synthetic offline candles and an explicitly labeled synthetic
entry predicate fixture. No network, no files, not OOS evidence.
Status is LOCKED while the gate is WAITING. Hermes3D shows the separate
read-only trace beneath Shadow Trading. Restart only API and rebuild
Office when safe. No shadow watcher, authorization, refreeze,
re-registration or dependency upgrade needed.
