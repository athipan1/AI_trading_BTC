# Phase 5.9.0.5.4 — Hermes Trusted Exporter Reliability

## Incident and scope

Termux showed the trusted exporter STOPPED, the research snapshot STALE,
and a generic lifecycle failure while trading, Hermes3D and the restricted
client remained running. The exporter shell entry point omitted the exact
native Termux parent exec loader allowlist already used by the restricted
client. This is a plausible cause of Android subprocess startup failure;
the exact on-device errno has not yet been observed.

## Changes

- Reuse the existing exact parent-only Termux exec loader allowlist.
  The exporter child environment remains clean_environment: no loader,
  trading credentials, Discord token, model keys or PYTHONPATH inheritance.
- Hold the existing exporter.lock as a lifetime lease, inherited by one
  detached worker. Serialize control operations with a separate private lock.
- Refuse symlink, hardlink, non-private or wrong-owner runtime control files
  using the existing runtime_lock helpers.
- Start only when already enabled. Stop cooperatively by removing the run
  marker and waiting for lease release; never signal a recycled PID.
- Report lifecycle, health, requested state, last refresh state, snapshot age
  and capture timestamp separately. A stale snapshot is not HEALTHY.
- Retry refresh failures at 5, 10, 20, 40 and then at most 60 seconds;
  restore the normal 300-second refresh interval after success. Keep the old
  snapshot unchanged when export fails so the existing 900-second expiry applies.
- Log only exception class and safe errno, not raw exception strings,
  credentials, environment or research payloads.
- A dead worker is reported FAILED when run is requested. Restart is an
  explicit operator action; there is no external always-on supervisor for
  Android process termination in this phase.

## Termux isolated upgrade

The exporter-only commands do not stop or restart trading, the restricted
client or Hermes3D. After the PR is merged, from the existing Termux checkout:

```bash
cd ~/AI_trading_BTC
git pull --ff-only origin main
bash scripts/btc-stack.sh exporter-restart
bash scripts/btc-stack.sh exporter-status
```

Do not source trading .env for exporter commands. The operator's existing
enabled marker is preserved. If disabled, start/restart does not enable it.

Expected after a successful fresh export: exporter RUNNING,
exporter_health HEALTHY, snapshot AVAILABLE, snapshot_age_seconds below 900.
STARTING or DEGRADED may occur while the loopback API is unavailable.
A new capture timestamp attests the export time, not the source's freshness.

If failed, inspect the sanitized diagnostics and private log:

```bash
bash scripts/btc-stack.sh exporter-status
tail -n 40 "$HOME/.local/state/btc-hermes/exporter.log"
curl -fsS --max-time 5 http://127.0.0.1:8000/health
```

Never loosen directory permissions, forward arbitrary LD_PRELOAD or export
trading secrets. If a stop times out, do not delete lock files or force a
second worker. Verify the current worker releases the lease first.

## Validation

Run ruff, full pytest, the Hermes bridge workflow and the native Termux-only
parent loader regression. Linux CI cannot confirm Android execve behavior;
the on-device acceptance gate is a fresh snapshot plus a stable exporter
and unchanged trading process IDs. No strategy, position, execution, risk,
research promotion or unrestricted Hermes permissions are changed.
