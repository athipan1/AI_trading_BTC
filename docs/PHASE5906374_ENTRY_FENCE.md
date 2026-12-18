# Phase 5.9.0.6.3.7.4 — Entry fence and exit continuity

The upgraded Futures engine checks the existing maintenance gate before
entry-only account/risk/order preparation, and retains the final locked
admission check. Active-position SL/TP and strategy exit routing remain
outside the entry gate. No new order or exit implementation is introduced.

The drain report distinguishes PID-bound gate adoption from global entry
suppression. DRAIN_OBSERVED is scoped to the tracked engine, not proof of
exclusive account access. Stop/restart/global suppression remain false.
A legacy interpreter without the gate cannot adopt this patch in place.

After CI and merge, run:

    python -m pytest tests/test_phase5906374_entry_fence.py tests/test_phase5906373_legacy_futures_drain.py -rs
    bash scripts/btc-stack.sh maintenance-preflight

Tests mock exit routing; they do not prove live protection or actual fills.
The existing candle fetch, state readiness and network dependencies remain.
Do not stop the legacy engine with active exposure or treat a flat snapshot
as a stop permit. An independently established offline boundary or supported
cooperative legacy control is still required. No runtime mutation, OOS change,
or automatic handoff is performed by this patch.
