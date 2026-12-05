# Phase 5.9.0.6.2 — Maintenance Dashboard & Exchange Readiness

## Purpose

Extend the Phase 5.9.0.6/5.9.0.6.1 maintenance gate with read-only evidence.
This phase does not authorize restarts or change trading runtime, strategies,
risk controls, state reconciliation, or notification delivery.

### Operator command (after merge)

From the repository root, with the usual Testnet credentials already present
in the operator shell environment:

```bash
python -m app.auto_trading.exchange_readiness check
```

The command uses the existing Spot Testnet and Futures Demo broker classes.
It performs six signed GET probes: Spot account, BTCUSDT open orders, Spot
open order lists (account-wide), Futures BTCUSDT position risk, Futures
BTCUSDT open orders and Futures BTCUSDT conditional/algo open orders.
It never submits, cancels or closes an order. API errors or malformed payloads
produce null (unknown), not zero. BTC inventory includes dust and unrelated
holdings; it is not a Spot strategy position count. The Futures count
comparison is only a count comparison, not fill, quantity or account identity
reconciliation.

The command requires a valid existing maintenance gate. It writes only
`state/maintenance/exchange-readiness.json`, a private atomic evidence
artifact. It does not create the maintenance gate, change its mode or mutate
position/attempt files. No keys, balances, quantities, order identifiers, raw
responses or exception messages are included. A successful exit code means
all six probes completed, not that maintenance is safe.

### Hermes3D

Existing GET `/runtime-operations` gains an additive `maintenance` object.
The existing read-only Runtime tab displays a Maintenance Readiness Center
in Thai/English without adding a new control endpoint. The browser does not
receive Binance credentials or call Binance. Evidence expires after 120
seconds from the beginning of the check; missing, invalid, future-dated
or stale evidence cannot be treated as flat exposure. Local state counts
are a snapshot collected during the command, not continuously refreshed.

The requested mode is not proof of live engine adoption. Research scheduler
health is not proof that there is no active research job. Both checks remain
explicitly unverified in this phase, and `readiness=BLOCKED` and
`restart_authorized=false` are unconditional. Do not use this dashboard as
authorization to restart, stop the trading engine, or resume entries.

### Validation

```bash
python -m pytest tests/test_phase59062_maintenance_readiness.py tests/test_phase59057_runtime_operations.py -rs
```

On Termux, run the collector and inspect its output without sharing any
environment variables or secrets. The UI requires a future safe deployment
of the API and Hermes3D overlay; this PR does not deploy or restart them.
Conditional-order endpoint support on the actual demo account must be
verified on that host. If unsupported, it remains unknown. The existing
DRAIN state and live positions are preserved.
