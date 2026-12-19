# Demo API and flat-state observation

Operator command: python -m app.auto_trading.futures_flat_acceptance inspect

Use the existing configured Futures demo credentials in the environment.
No credentials or raw exchange responses are printed. Two signed GET
snapshots check one-way mode, BTCUSDT positionRisk, openOrders and
openAlgoOrders, bracketed by local position, attempt, process and gate reads.
Empty positionRisk is allowed by the existing futures_positions validator.
Local classification reuses the legacy drain reconciliation checks.
This is a separate inspection path; the legacy active-short inspector is unchanged.

The command always exits 1 because it cannot authorize handoff. A matching
snapshot is not an atomic exchange snapshot or proof of exclusive ownership.
It does not validate a single algoOrder response without an actual known order.
No real demo requests were made during development; operator execution is
required. No POST, DELETE, process signals, state writes or gate changes.

Tests: python -m pytest tests/test_phase59063710_flat_acceptance.py -rs
