# Phase 5.7.8 — Portfolio Promotion Gate

Separate read-only evaluation of the existing Phase 5.7.7 SQLite ledger.
Never edits a pinned replay file or changes a strategy, portfolio, OOS clock,
V1/V2 evidence, production execution or Promotion Gate for V1.

## Register once

After updating and testing, while the original collector continues:

```bash
cd ~/AI_trading_BTC
PYTHONPATH=. python scripts/run_phase578_portfolio_gate.py register
PYTHONPATH=. python scripts/run_phase578_portfolio_gate.py status
```

Registration creates only `state/research/phase578_gate_registration.json`
(exclusive creation, evaluator source hash and experiment hash). It cannot
overwrite a registration. Never delete it to try again. Back up separately.
The evaluation starts at the first full H1 opening strictly after registration
(or original eligible start if later). Prior observations remain intact; they
are excluded from test-window returns and trade statistics. The previous
closing mark is the opening equity of the evaluation; carried positions affect
equity returns but only trades whose decision is inside the window enter trade
statistics. Risk and latched breakers are checked across the entire original
experiment. No reset or additional historical data fetch.

Fixed endpoint: original Phase 5.7.7 start + 5,000 hours. No early acceptance,
no picking a favorable date. Minimum 90 days and at least 100 closed trades
in both base portfolios and V2 stress. If the remaining window is too short,
registration fails; if the sample is too small at the end, reject. These are
predeclared engineering screening thresholds, not empirically validated
guarantees. Register before examining future results; prior knowledge or
manual interference cannot be eliminated by software.

## Decision contract

- WAITING: registered, collector healthy, fixed endpoint not reached.
- BLOCKED: missing/invalid/stale evidence, changed frozen source/evaluator or
  registration. NOT_REGISTERED: explicit registration needed.
- REJECTED: fixed endpoint reached with insufficient sample or any failed gate.
- ELIGIBLE_FOR_SHADOW_REVIEW: all gates pass; human review only.

Candidate base: positive marked return and net closed-trade expectancy,
profit factor >=1.3, annualized daily Sharpe >=1 (zero risk-free rate),
strictly better marked return than control, sampled drawdown <=10% and no
worse than control. V2 base/stress must have no latched breaker or observed
nonpositive equity across the experiment. Stress: positive return/expectancy,
return no worse than control stress, sampled DD <=10%. At least 10 closed
candidate trades in each BULL_TREND and BEAR_TREND entry regime. Entry regimes
are a proxy, not a comprehensive market coverage measure; the ledger does
not include all OHLCV/regime classifications.

Profit factor is gross positive net trade PnL / absolute gross negative net
trade PnL; undefined values are null, positive/no losses separately flagged.
Daily returns are non-overlapping 24-hour marks, incomplete last day excluded
from statistical metrics only. Sortino uses RMS negative daily returns;
undefined ratios are null. Paired circular moving-block bootstrap (7-day
blocks, 2,000 seeded replicates) computes lower 2.5% quantile of candidate
mean daily log return and of paired excess mean daily log return. Both must
be >0 at the fixed endpoint (two one-sided tests with nominal Bonferroni
allocation). Serial dependence/nonstationarity beyond the model, limited
observations and synthetic execution mean this is approximate evidence,
not proof of edge or a guarantee of statistical coverage.

Ledger checks reuse the read-only hash chain; also check source hashes, policy
hash, registration hash, chronological unique closed trades, cash
reconciliation and latched breaker monotonicity. The gate does not re-download
or independently verify public candles; hashes cannot detect malicious
replacement or full rollback without an external anchor. No real futures
margin/funding/liquidation or intrabar drawdown validation.

## Monitoring

Hermes3D displays the gate inside the existing Portfolio tab via an additive
`portfolio_promotion_gate` key on /research/operations. Update only API and
Office if needed; do not restart the collector, alter pinned source files,
or update Python/Pydantic during collection.

Optional separate LINE monitor (credentials already exported):

```bash
nohup env PYTHONPATH=. python scripts/run_phase578_portfolio_gate.py watch --line-alerts \
  > state/research/phase578_gate_monitor.log 2>&1 < /dev/null &
echo $! > state/research/phase578_gate_monitor.pid
```

Milestones: 30/90/180 days, 25/50/100 V2 closed trades and final decision.
Separate delivery state; no acknowledgement on failed send; a crash between
delivery and acknowledgement can duplicate an alert. Existing Phase 5.7.7
monitor remains responsible for collector health. No new broker credentials
or execution privileges. `promotion_allowed` is always false.

```bash
PYTHONPATH=. pytest -q tests/test_phase578_portfolio_gate.py
```
