# Phase 5.7.7 — Prospective Portfolio OOS

Research-only H1 execution-stress simulation, not exchange execution-grade fills.
No trading keys, order submission, production PositionStore, V1/V2 evidence
mutation, policy retuning or promotion. Phase 5.7.6 default capital/risk/cost
assumptions are frozen unchanged; four independent accounts (canonical and V2,
each base and cost stress) use identical Binance public Spot candles.

## Termux / VPS

From the repository root, use the **existing** Phase 5.7.2 manifest.
First initialize the new experiment **once** (real current UTC time):

```bash
cd ~/AI_trading_BTC
PYTHONPATH=. python scripts/run_phase577_portfolio_oos.py freeze
```

Do not delete or regenerate the new database to change assumptions or restart
the OOS clock. The first eligible decision candle opens strictly after this
freeze; 300 preceding H1 bars are only indicator warmup. The first entry is
at the next open. The first evidence appears after two complete eligible H1
bars. The previous V2 OOS count is never copied.

```bash
PYTHONPATH=. python scripts/run_phase577_portfolio_oos.py once
PYTHONPATH=. python scripts/run_phase577_portfolio_oos.py status
```

Optional independent watcher, once per device (does not start any trading):

```bash
mkdir -p state/research
nohup env PYTHONPATH=. python scripts/run_phase577_portfolio_oos.py watch \
  > state/research/phase577_watcher.log 2>&1 < /dev/null &
echo $! > state/research/phase577_watcher.pid
```

Check the log and status. After Android kills Termux, restart only the watcher,
not the freeze. The database uses a transaction to append all new H1 equity and
closed trades together; replays from the same fixed origin and verifies every
previous row, source prefix, and code pin before appending. Missing candles,
changed policy/source/code, or incompatible runtime fail closed. Source
revisions are checked when advancing to a new H1 boundary.

The file is `state/research/phase577_portfolio_oos.sqlite3`. Back up the database
using SQLite's backup API (or copy after stopping the watcher); do not copy a
live file while a transaction is active. Hash chains detect accidental changes,
not malicious database replacement or rollback to an old complete backup.
Keep an independent backup/hash anchor. The CLI never recreates a missing
database implicitly. One experiment per project; custom directory is for
deployment paths, not a new attempt after seeing results.

The bounded horizon is 5,000 eligible H1 bars plus 300 warmup bars. Full replay
is deliberately simple and can become slow on Termux; do not reset the clock
or silently truncate. A future incremental checkpoint implementation needs
parity tests and explicit migration. Python/Pydantic and replay source hashes
are pinned; preserve the environment when migrating hosts.

The synthetic fixed initial stops, sampled drawdown, costs, collateral model
and limitations from Phase 5.7.6 remain. No real Futures margin/liquidation,
historical funding, order book or exchange-confirmed fills. This is separate
prospective simulated evidence, not permission to promote or trade.

```bash
pytest -q tests/test_phase577_portfolio_oos.py
```

## Read-only monitoring

The existing `/research/operations` response adds a separate `portfolio_oos`
projection; V1/V2 fields and overall state remain unchanged. Hermes3D adds a
bilingual Portfolio tab with four accounts and the latest 168 base equity
marks. Rebuild/restart only the affected runtime/office after merging when
safe; the independent collector does not require either restart. For a
separate host expose the SQLite file and its directory read-only to runtime
(or use a consistent SQLite backup updated separately, with freshness checks).
Set `RESEARCH_PORTFOLIO_OOS_LEDGER` if the default mounted path differs.

Optional independent LINE monitor uses existing exported LINE credentials;
does not send orders and does not change evidence. Run only after freeze.

```bash
PYTHONPATH=. python scripts/run_phase577_monitor.py
# Optional background health/LINE monitoring:
nohup env PYTHONPATH=. python scripts/run_phase577_monitor.py --watch --line-alerts \
  > state/research/phase577_monitor.log 2>&1 < /dev/null &
echo $! > state/research/phase577_monitor.pid
```

Notifications use the existing transition/repeat/recovery policy with an
independent state file. A failed send does not acknowledge the alert.
The monitor must remain running separately to detect a stopped collector.

## Android / Termux initialization compatibility

Python builds on Android can omit `os.link`. Ledger initialization now uses
exclusive file creation (`O_CREAT | O_EXCL`) and one SQLite transaction for the
schema, frozen pin and immutable triggers. No hard links are needed. If
initialization is interrupted before commit, an invalid reserved ledger may
remain; do not delete or refreeze it automatically. Inspect and preserve it
for explicit recovery. Existing ledgers are never overwritten. Because source
hashes are pinned, a ledger already frozen on the earlier implementation must
not be silently migrated; retain its original code/environment or plan an
explicit audited migration. The reported Termux failure occurred in temporary
pytest ledgers, not evidence of a real experiment having been initialized.
