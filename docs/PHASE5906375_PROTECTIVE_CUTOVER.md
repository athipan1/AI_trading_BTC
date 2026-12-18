# Phase 5.9.0.6.3.7.5 — Protective exit planning stage

This is a read-only candidate planner, not an execution service. It reuses
the existing drain evidence, checks one-way mode and price filters, and
rounds the original short SL/TP inward using Decimal. Candidate close-all
conditional orders are illustrative; API acceptance and trigger semantics
have not been validated on the demo exchange. No POST or DELETE is implemented.

After CI and merge, in the trusted Native Termux environment:

    python -m pytest tests/test_phase5906375_protective_cutover.py -rs
    python -m app.auto_trading.futures_protective_cutover inspect

The inspect command always exits nonzero. PLAN_REVIEW_REQUIRED is not
permission to submit candidate orders manually. A close-all conditional
order can affect a later position if left behind; two independent orders
are not an atomic OCO. The legacy software exit can race with exchange
triggers. Do not install these candidates or stop the legacy process.

Before execution support, establish exclusive account/writer ownership,
a verified entry fence, actual API semantics, durable order identity and
ambiguous-response handling, sibling cancellation, actual fill reconciliation
and a guarded exit ownership transfer. Repeated observations are not atomic.
No stop, restart, recovery, OOS or accounting mutation is authorized.
