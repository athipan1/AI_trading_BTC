# Phase 5.9.0.5.3 — Spot Triple EMA Orphan Recovery

## Scope and guarantees

Extends the existing SpotOrphanAuditService and quarantine CLI. No trading engine,
strategy, order submission, state reset, research gate or accounting change.
The EMA branch is deliberately conservative: it supports only triggered
BTC/USDT Spot long Triple EMA records with a historically reconciled entry.

A missing order or empty current exchange history cannot prove a Testnet reset,
nor prove the position was sold. A changed API account can look identical.
The operator must independently establish that the old exchange history is no
longer available in the intended Testnet account before authorizing quarantine.
Account balances are evidence only; they are not proof of reset or ownership.

## Gates

- Target is SL_HIT/TP_HIT, strategy triple_ema, side buy, mode close_below_ema50.
- Historical entry fill exists locally, with no recorded exit, closure or PnL.
- Signed entry lookup returns NOT_FOUND and entry fills are absent.
- Current BTCUSDT allOrders, myTrades and openOrders responses are empty;
  any symbol order/trade evidence blocks this narrow recovery path.
- No other unresolved BTC/USDT position exists in the Spot store.
- Both strategy state files exist and have no halted or unfinished attempts.
  The Triple EMA attempt must be the matching FINALIZED BUY.
- CLI apply requires explicit confirmation and offline writers; known live
  managed writer PIDs are rejected. The operator must also verify unmanaged
  writers are stopped. PID files are not a universal process lock.
- PositionStore and strategy state backups precede the mutation. Exchange
  evidence is fetched again before applying; local changes during the audit
  cause refusal.

## Read-only audit

From the intended Termux checkout, with the correct Testnet credentials already
configured, use the existing command (substitute the correct order ID):

```bash
cd ~/AI_trading_BTC
(
set -a
source .env
set +a
export PYTHONPATH="$PWD"
python -m scripts.quarantine_spot_testnet_orphan --order-id 5330448
)
```

Review all checks. ELIGIBLE_FOR_QUARANTINE means the mechanical gates passed;
it does not authorize mutation or establish a reset.

## Operator-approved recovery

Only after reviewing the evidence and confirming account continuity/history
discontinuity, stop the stack and verify all Spot writers, including any
unmanaged processes, have stopped. Use the real state paths (override
--position-store, --baseline-state, --triple-ema-state, --pid-dir if needed).
Do not run this if the account is wrong or exposure is uncertain.

```bash
bash scripts/btc-stack.sh stop
pgrep -af 'run_binance_testnet_auto|monitor_binance_testnet_positions|uvicorn app.api.main'
```

If any writer remains, do not proceed. After a fresh successful audit and
explicit operator approval, run the existing CLI with the additional
--apply, --confirm BINANCE_SPOT_TESTNET_ORPHAN_QUARANTINE,
--writers-stopped and --confirm-account-discontinuity flags.

The original record becomes ORPHANED / EXCHANGE_HISTORY_LOST, retaining entry
data and evidence. Exit order, price, close timestamp and realized PnL remain
null. The two auto-state files are backed up but not modified. Existing
PositionStore unresolved-position filtering releases only the recovered slot;
existing fill reconciliation and research qualification exclude the orphan.
No order is sent by the recovery command.

Before restarting, verify the backups, orphan status, preserved histories and
strategy state. Restarting the trading stack may evaluate a new closed candle
and submit a new Testnet BUY if the normal strategy/risk checks approve it.
Do not restart until that behavior is intended.

## Verification

Run `ruff check .` and `pytest tests/test_spot_orphan_recovery.py`, then full CI.
Regression coverage includes baseline compatibility, successful EMA quarantine,
explicit confirmation, missing/unsafe state, stale audit, malformed exchange
payload, nonempty history, no synthetic close, terminal fill reconciliation and
research exclusion. No live state changes are part of the PR.
