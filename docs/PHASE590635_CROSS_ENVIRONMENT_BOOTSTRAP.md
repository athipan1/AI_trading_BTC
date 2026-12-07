# Phase 5.9.0.6.3.5 — Cross-Environment Process Classification & Safe Bootstrap

## Incident and scope

The operator observed native Termux scheduler PID 28546 and a PRoot Python
scheduler PID 19326 (parent 19299, ancestor 2994). Both referenced the same
checkout, daily runner and scheduler state via relative/absolute paths.
These numbers are evidence from the incident, never allowlisted or acted
upon by code. The inspection cannot determine whether the two schedulers
actually ran OOS work concurrently or damaged evidence.

This phase adds positive-only cross-environment process discovery, a
dedicated flock diagnostic, interpreter import smoke test and guarded
startup of the existing scheduler. It does not stop legacy processes,
choose a preferred environment automatically, edit cron, or perform the
trading runtime handoff. Existing full restart authorization stays false.

## Inspection

After merge and regression tests, on the Native Termux host:

    cd ~/AI_trading_BTC
    python -m app.research.cross_environment inspect | python -m json.tool
    bash scripts/btc-stack.sh maintenance-inspect | python -m json.tool
    bash scripts/btc-stack.sh maintenance-handoff-status | python -m json.tool

The first command reports scheduler candidates, observed invocation,
PID/start/parent, visible ancestors and children, native/PRoot observation,
tracked PID match, and canonical runner and state file inode equality.
It reports no raw argv or environment. Missing guest-only paths are
UNVERIFIED rather than translated speculatively. Same inode is point-in-time
evidence, not a guarantee about later atomic replacements. Token mentions
without an observed Python invocation remain conservative candidates.
The same evidence is included in maintenance inspect/preflight and
additional visible candidates/jobs block offline handoff.

Inspect returns 1 deliberately; the report is not a stop/restart permit.
Restricted Android /proc visibility, PID churn, guest mappings, detached
jobs, cron, unmanaged scripts and other writers prevent proving global
absence. An empty visible-children list is not proof of idle.

## Cross-environment lease and environment checks

Run the following in Native Termux and the already configured Research PRoot
environment using the same checkout. Do not create a new scheduler or run
the actual pipeline to test the lock.

    python -m app.research.cross_environment environment-check

Use the actual interpreter in each environment (for the observed guest,
the operator may need /root/ai-trading-research-venv/bin/python). This checks
imports in that interpreter only; it does not attest the configured
PYTHON_BIN, research data, credentials, notifications or complete pipeline.

In the first terminal:

    python -m app.research.cross_environment lease-probe --hold-seconds 60

While the first prints HELD, in the second environment:

    python -m app.research.cross_environment lease-probe

Expect BUSY with the same device/inode identity. Repeat in the reverse
direction. After the holder exits, expect HELD again. Both environments
must share the existing private research-maintenance directory. This probe
uses only cross-env-probe.lock, not scheduler.lock or job.lock. It does not
change either DRAIN mode, run Research or modify OOS data. If both see HELD
at the same time, identities disagree, or either is UNVERIFIED, do not
assume the shared lock protocol works across the environments. Do not
delete or chmod production locks to force a pass. Actual PRoot compatibility
must be established by these host tests; CI exercises real Linux subprocess
contention, not PRoot.

## Scheduler ownership and guarded bootstrap

Updated scheduler entrypoint checks visible candidates and the tracked
scheduler PID before and after acquiring the existing lifetime singleton
lease. It refuses concurrent candidates even when their scope is unknown.
A paused/unavailable gate prevents a new scheduler iteration before runner
invocation; the daily runner retains its own admission fence. The managed
scheduler lease observation is occupancy only, not proof of who holds it.

For a future independently verified offline research boundary, select
exactly one environment based on the configuration and import results.
Only after verifying both old schedulers and their jobs have safely exited,
that their launch sources/cron will not restart competing writers, and
that both environments contend on the same diagnostic lock, an operator
can invoke the existing scheduler in the selected environment using
the explicit bootstrap interface:

    python scripts/run_phase562_termux_scheduler.py \
      --bootstrap-confirm LEGACY_RESEARCH_OFFLINE_CONFIRMED \
      --bootstrap-research-lock /absolute/reviewed/actual/runner/lock

The lock argument must be the actual reviewed LOCK_DIR from the trusted
daily configuration (or its default RESEARCH_DIR/.phase562_daily.lock).
This command is NOT to be executed on the current live installation.
It requires the default runner/state paths, existing scheduler schema,
existing Research DRAIN with idle managed job, readable self PID,
no visible competing scheduler/job, an absent reviewed runner lock,
no pending offline trading handoff and successful import smoke test.
It does not initialize an absent gate for bootstrap. It holds the
existing scheduler singleton lease, runs in the foreground and does
not resume Research or Trading. No legacy signal is sent or PID file
rewritten. A separately launched scheduler will not automatically be
registered as a native stack PID; ownership/monitor integration and
acceptance are still required. Do not use normal start or kill as a
shortcut around this review. The explicit confirmation is an operator
attestation, not proof that all writers are gone. Existing in-memory
legacy schedulers do not retroactively adopt any of these protections.

Full Trading Runtime handoff and legacy termination remain separate
blockers, including any current Spot position/protective orders. No
PositionStore, Accounting, Strategy, SL/TP or OOS policy changes.

## Validation

    python -m pytest tests/test_phase590635_cross_environment.py \
      tests/test_phase590634_offline_handoff.py \
      tests/test_phase590632_research_quiescence.py \
      tests/test_phase562_daily_scheduler.py \
      tests/test_phase59063_guarded_update.py -rs

Regression tests reproduce the observed native/PRoot argv/exe and state
paths, distinguish unknown mappings and token-only candidates, test
actual subprocess lock contention, bootstrap refusal, DRAIN scheduling
and read-only singleton observation. GitHub CI and Termux acceptance
are required. No live bootstrap or deployment is performed by this PR.
