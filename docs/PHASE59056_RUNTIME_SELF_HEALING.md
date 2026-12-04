# Phase 5.9.0.5.6 — Runtime Self-Healing & Safe Recovery

## Scope

An opt-in trusted host watchdog, independent of the Phase 5.9.0.5.5 health
monitor. It reuses existing private lifecycle controls, process leases and
Hermes Discord notifier. It is not a model tool, trading agent or shell
command API.

The initial automatic recovery allowlist is exactly:

- trusted-exporter
- health-monitor

Both have explicit persistent enabled/run intent, a private lifetime lease
and a serialized lifecycle. The watchdog starts a requested dead worker only;
it never kills or restarts a live worker, modifies enable/run intent for a
stopped service, or starts an unmanaged worker.

Trading execution, spot/futures engines, monitor, research scheduler, runtime
API, sidecar, Hermes3D Office and restricted AI client are not recovery targets.
The restricted client intentionally fails closed on fatal failures to avoid
replaying commands/resetting analysis budgets. Office has no equivalent
durable intent/lease contract. These remain operator-managed. The existing
Health Monitor continues to report their health.

## Safety policy

- Explicit operator opt-in with recovery-start; a later full stack start
  resumes an enabled watchdog. Full stack stop first stops the watchdog and
  refuses to continue if it cannot verify lease release.
- Observe every 30 seconds after completion of the previous check; require
  two consecutive REQUESTED_DEAD observations.
- Recheck operator intent and the absence of a live lease under the target's
  existing lifecycle control lock, then invoke only its fixed start function.
- At least 300 seconds between starts; at most three starts within a rolling
  3600-second window per target. The attempt is persisted before launch.
  The budget survives watchdog restarts, including uncertain launches.
  Backwards clock changes block attempts until time becomes consistent.
- When the budget is exhausted and a target remains requested/dead after
  cooldown, latch automatic recovery and attempt a single Discord escalation.
  No repeated escalation on subsequent checks. The latch persists until an
  operator resets it. A manual target start remains possible.
- START_ACCEPTED means the start function accepted the launch; it is not
  proof that the service is ready. Verify exporter HEALTHY and snapshot
  AVAILABLE, or Health Monitor RUNNING with fresh checks separately.
- Persist the last 200 recovery events in a private atomic state file.
  Escalation delivery may be CONFIRMED, NOT_CONFIGURED or UNCONFIRMED.
  Ambiguous delivery is not replayed; exact-once delivery is not guaranteed.
- Scrub trading credentials, model keys, arbitrary loader settings and
  PYTHONPATH. The trusted watchdog launcher alone may retain the exact
  existing native Termux exec shim; exporter and health children still use
  their existing scrubbed environments.
- Never grant Hermes trade execution, promotion or general command authority.

The watchdog cannot repair Android killing the entire Termux process group,
the watchdog itself, a live-but-hung lease holder, or an invalid private
state/configuration. Do not delete lock files or loosen permissions. This
phase is a conservative start-only recovery mechanism, not an external
always-on supervisor.

## Termux activation after CI and merge

Without stopping trading:

```bash
cd ~/AI_trading_BTC
git pull --ff-only origin main
bash scripts/btc-stack.sh recovery-start
bash scripts/btc-stack.sh recovery-status | python -m json.tool
bash scripts/btc-stack.sh health-status | python -m json.tool
```

Expected: watchdog RUNNING, enabled/run_requested true, both allowlisted
targets LEASE_ACTIVE if already running, trade_execution/promotion_allowed
false. Existing trading PIDs should stay unchanged.

Control commands:

```bash
bash scripts/btc-stack.sh recovery-status
bash scripts/btc-stack.sh recovery-stop
bash scripts/btc-stack.sh recovery-disable
```

Stop keeps the opt-in for the next full stack start; disable removes it.
For planned maintenance, use the target's official stop command (which
clears run intent), or stop the watchdog first. Do not use PID-file deletion
or forced signals as an operational recovery procedure.

After investigating a latched failure, stop the watchdog and explicitly
reset its recovery budget; type the requested confirmation. Audit history
is preserved. Then start the watchdog if desired.

```bash
bash scripts/btc-stack.sh recovery-stop
bash scripts/btc-stack.sh recovery-reset
bash scripts/btc-stack.sh recovery-start
```

Private state/log:
`$HOME/.local/state/btc-hermes/runtime-recovery/incidents.json`,
`$HOME/.local/state/btc-hermes/runtime-recovery/watchdog.log`.

## Acceptance

Run Ruff, full pytest and Hermes bridge CI. Regression tests simulate
unexpected worker death, intentional stop, live leases, lifecycle conflicts,
persistent attempt budgets, backward clock, one-shot escalation, interrupted
attempts and secret isolation; no real exchange requests. Native Termux
acceptance separately verifies the watchdog, unchanged trading PIDs, target
readiness and intentional-stop preservation. CI does not prove native
Android spawn behavior or real Discord delivery. Do not intentionally
terminate trading services to exercise this phase.
