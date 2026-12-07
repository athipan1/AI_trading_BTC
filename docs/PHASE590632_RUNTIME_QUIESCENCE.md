# Phase 5.9.0.6.3.2 — Runtime Quiescence & Safe Lifecycle Handoff (research foundation)

## Scope

Implement a cooperative research admission fence and a lifecycle handoff
foundation for the native checkout. This does NOT implement full-stack
restart execution. Trading entry gate, engine exit/risk behavior, position
and fill state, accounting, promotion rules and OOS data remain unchanged.

The current native Termux kernel may not provide /proc/PID/task/PID/children.
An idle process or an absent legacy runner directory lock is not proof
that all writers are quiescent. The new managed job lease provides a
separate kernel-lock-based admission observation without requiring that
children interface. Unmanaged/manual jobs, an older already-running
pipeline, other checkouts and old schedulers are not attested by it.

## Research admission protocol

The public scripts/run_phase562_daily.sh remains the same entrypoint for
native scheduler and cron. It sources the same trusted operator config,
validates checkout identity and dispatches the unchanged ordered research
stages in scripts/run_phase562_daily_pipeline.sh through the new gate.
The existing runner directory lock remains in place; contention returns
75 (deferred) instead of false success. No existing runner lock is removed
by the gate. The internal script requires an inherited lease descriptor;
this is an accidental-invocation guard, not a security boundary against
the same host user.

The gate is separate from the trading gate, under state/research-maintenance.
The private control lock serializes mode changes and admission. A separate
private nonblocking job lease remains held for the admitted pipeline and
is inherited by the child. The operator can set DRAIN while a job holds the
lease; that admitted job may finish, but no new managed job is admitted.
A second cooperating scheduler is refused by a lifetime scheduler lease.
No process is killed by a gate command.

A new directory initializes NORMAL to preserve existing scheduled research.
Missing mode or unsafe file in an existing directory fails closed. Explicit
pause may initialize the gate. Do not delete, replace or edit the private
directory or lock files while any participant is running. Same-UID
tampering, other checkouts and external writers are outside the protocol.

## Operator commands (after merge and tests)

```bash
cd ~/AI_trading_BTC
python -m app.research.admission status
python -m app.research.admission pause
python -m app.research.admission status
bash scripts/btc-stack.sh maintenance-inspect
```

Pause is explicit and persists across process exits. It does not alter
Trading DRAIN or credentials. Reported RUNNING means a managed job lease
is held (including admission), not necessarily that a research stage is
actively computing. IDLE means no managed lease was held when inspected.
managed_admission_quiesced=true means DRAIN and an idle managed lease were
observed under the control lock, not that all writers or the old scheduler
have stopped. The preflight still independently checks legacy runner lock,
process identity and children availability. Both legacy and managed checks
remain distinct; research_job_verified and restart_authorized stay false.

Only when intentionally ending the research pause, explicitly use:

```bash
python -m app.research.admission resume --confirm RESUME_RESEARCH
```

Resume refuses while an admitted job holds the lease. A deferred new
scheduler run returns DEFERRED without writing scheduler success/attempt
state; an old in-memory scheduler sees nonzero (FAILED) and can retry.
The new scheduler handles a targeted SIGTERM/SIGINT cooperatively, waiting
for the synchronous iteration and its state write before exiting instead
of terminating the child. It does not handle forced kills or group signals.
No command in this phase sends a signal to a live scheduler.

## Remaining lifecycle safety work

Old in-memory trading processes still do not enforce Trading DRAIN or
publish adoption. The new shell entrypoint applies only to future managed
research invocations; an already running old pipeline is not retroactively
fenced. Legacy stop/start, Docker lifecycle and unmanaged validation/API
writers are not made safe by this change. Native full restart remains
unconditionally blocked. A later transaction needs to fence all actual
writers, prove account identity and termination, recheck live exchange
state and local stores while fenced, and verify post-start recovery.
Do not use legacy stop/start to bypass the block. Spot inventory requires
review; no liquidation or order placement is implemented.

## Validation

```bash
python -m pytest tests/test_phase590632_research_quiescence.py \
  tests/test_phase562_daily_scheduler.py \
  tests/test_phase59063_guarded_update.py -rs
bash -n scripts/run_phase562_daily.sh
bash -n scripts/run_phase562_daily_pipeline.sh
```

Coverage includes pause while leased, duplicate job/scheduler refusal,
inherited lease after the parent descriptor closes, real child FD
inheritance, invalid gate, deferred scheduler state and cooperative
iteration completion. Existing stage-order tests target the moved pipeline.
GitHub CI and actual Termux flock/descriptor inheritance still require
acceptance. No live pause, restart, deployment or research run was performed
as part of this PR.
