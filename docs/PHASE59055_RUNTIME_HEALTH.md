# Phase 5.9.0.5.5 — Runtime Health & Notification Deduplication

## Scope

An opt-in, native Termux trusted host service, independent of trading and the
restricted Hermes model client. Uses the existing HermesDiscordNotifier,
including private channel ACL validation and acknowledged delivery. No new
bot identity, model invocation, command tools, trading authority or production
state changes. Only this new monitor's incident notifications are deduplicated;
existing trading and research notification producers are unchanged.

## Health signals

Every 30 seconds after the previous check completes, inspect six native
managed process PID files and the process command line (not its environment),
the loopback runtime health endpoint, the office HTTP endpoint, trusted
exporter health/snapshot and restricted client lifecycle. Disabled exporter
or managed client is not an incident. Spot and futures additionally require
a recent log (300-second threshold) and latest strategy/fill observations
from a bounded 64 KiB tail. Known check errors, halt, reconciliation-required
and fill-error events are mapped to a fixed ENGINE_ATTENTION label.
No raw exception, position, price, credentials or log text is sent.

PID and HTTP checks are liveness indicators, not proofs of execution
correctness. Unavailable /proc data yields UNKNOWN; a missing PID file
is STOPPED. Sidecar, scheduler and Spot Monitor checks are process-only.
The bounded log probe is not a complete event audit. Configure trading
poll periods below the 300-second threshold; unusually slow cycles may
trigger an incident. Office HTTP checks do not inspect the 3D UI.

## Incident policy

Two consecutive unhealthy checks open one incident per service. A change in
reason while open does not create another alert. Two consecutive healthy
checks close the incident and create a recovery notification with observed
duration. Disabling an optional service closes its incident locally without
claiming recovery. Incidents, counters, sequence and the latest 200 history
records persist in the private runtime-health/incidents.json file. The status
command shows the latest ten. Do not delete the state to silence alerts.

The service saves the transition before trying delivery. A confirmed Discord
acknowledgement sets CONFIRMED. Missing notifier is NOT_CONFIGURED; failed,
ambiguous or interrupted delivery is UNCONFIRMED. It deliberately does not
retry an ambiguous transition: at-most-one attempt per transition may lose
an alert but avoids automatic duplicate POSTs. This is not exactly-once
delivery. Different services can each open an incident for the same root
cause. No cross-producer deduplication or incident reminders in this phase.

## Termux activation after CI and merge

```bash
cd ~/AI_trading_BTC
git pull --ff-only origin main
bash scripts/btc-stack.sh health-start
bash scripts/btc-stack.sh health-status
```

The start command explicitly opts in; subsequent stack starts resume it.
Health-only commands do not restart trading or Hermes3D. The shell reads the
existing trusted .env in a subshell and passes only the notification mode and
alert channel routing values alongside the clean system environment. The
existing exact Termux parent loader is allowed only for the Python launcher,
never its worker. For Discord delivery, the existing configuration must
select BTC_NOTIFICATION_CHANNEL=HERMES_DISCORD with a validated private
BTC_HERMES_ALERT_CHANNEL_ID. Other modes are observation-only, no fallback.
The existing private config is read only by the trusted notifier when sending.

```bash
bash scripts/btc-stack.sh health-status
bash scripts/btc-stack.sh health-restart
bash scripts/btc-stack.sh health-stop
bash scripts/btc-stack.sh health-disable
```

Stop keeps opt-in for the next full stack start; disable removes opt-in.
Before planned maintenance stop the monitor; a full stack stop requests its
cooperative shutdown before stopping other services. If stop times out,
check health-status and wait for the lease to release; do not remove locks.
History survives restart, including open incidents. The monitor is not an
external watchdog: an Android kill of the entire monitor requires an
operator restart and cannot be reported by the killed monitor itself.

Private logs:
`$HOME/.local/state/btc-hermes/runtime-health/monitor.log`.
Do not loosen permissions or delete lock files.

## Acceptance

Run Ruff, full pytest and Hermes bridge CI; then activate on native Termux.
Verify monitor running and fresh checks, unchanged trading PIDs, no new
alerts while healthy, and private Discord delivery using a controlled
non-trading-service failure/recovery test. Do not intentionally stop a
live execution process or modify PositionStore to simulate failures.
Check incident IDs, delivery states, and unchanged security restrictions.
Linux CI cannot attest native Android liveness or real Discord delivery.
