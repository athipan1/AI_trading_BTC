# Protective exit lifecycle — offline model

Extends the planning stage with immutable leg transitions, deterministic
account/entry/generation-scoped candidate IDs, timeout ambiguity and
normalized fill quantity review. No live adapter or persistence is wired.
The caller-supplied account binding and fill verification are simulation
inputs, not proof of account identity or actual exchange fills.

Existing writer_lease is cooperative and checkout-local. It cannot prove
exclusive execution ownership against legacy or external clients. This
model always denies submission, cancellation and restart authorization.
No production state, research, or accounting is changed.

Before live integration: validate current Demo algo API contract and
trigger/terminal semantics, persist intent before submission using the
existing private atomic journal primitives, bind actual account identity,
establish external writer isolation and entry fencing, verify actual fills
and fees, and reconcile sibling cancellation. Do not retry an ambiguous
submission merely because a query returns no order.

Run offline tests:

    python -m pytest tests/test_phase5906376_protective_lifecycle.py -rs

No live cutover or exclusive ownership has been achieved.
