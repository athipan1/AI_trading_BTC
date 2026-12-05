# Phase 5.9.0.5.7 — Runtime Operations Dashboard

## Overview

Adds an independent Runtime tab within the existing Research Operations drawer
on Hermes3D Office. It reuses the existing Thai/English selection and mobile
scroll container; no additional floating HUD, trading controls or recovery
buttons are introduced. The tab loads only while selected and expanded.

## Read-only contract

GET /runtime-operations on Trading Runtime, and the existing Office proxy
GET /api/trading-runtime?resource=runtime-operations, expose a versioned
projection of the two existing trusted host journals:

- ~/.local/state/btc-hermes/runtime-health/incidents.json
- ~/.local/state/btc-hermes/runtime-recovery/incidents.json

The projection opens only fixed names read-only, checks owner/private mode,
rejects symlinks and non-regular/hardlinked files, and bounds each state file
to 256 KiB. It does not create directories, marker or lock files, inspect
processes, call lifecycle functions, send notifications or modify trading,
research, promotion or recovery state. Unknown keys and raw strings are
not forwarded; service names, statuses, delivery states and events are
allowlisted. Dates and nonnegative integer fields are normalized. No raw
logs, configuration, channel IDs or credentials are returned.

The API is an operational data view on the existing runtime network surface,
not a new authentication boundary. Keep runtime and Office access private;
do not expose the ports publicly. It is not added to the restricted Hermes
model tool registry. Separate UIDs/containers without the trusted host state
will show NOT_CONFIGURED or UNAVAILABLE rather than copying private data
or loosening permissions.

## Display

- Ten services, last recorded observations and active incident IDs.
- Health Monitor/Recovery Watchdog heartbeat timestamp and age.
- Healthy/total and active incident count only for a fresh, complete health
  observation. Missing/unknown/partial information uses null, not zero.
- FRESH means a requested service's state was recorded 0–180 seconds ago;
  it does not attest a live PID or lease. Stale, missing, disabled, stopped
  and future timestamps are differentiated. Historical rows are labeled.
- Two fixed recovery targets, rolling-hour attempt count, maximum attempts,
  remaining cooldown, latched flag and uncertain clock/budget state.
- Latest 20 incident records and latest 20 recovery records, including
  Discord delivery acknowledgments. START_ACCEPTED is not readiness proof.
- Read-only/no-trade/no-promotion permissions remain fixed.

The tab fetches with GET/no-store on a 10-second delay after completion, an
8-second timeout and abort/cleanup when unmounted. It clears data when
a request fails; research endpoint failures do not hide the Runtime tab.
The underlying monitor and watchdog retain their existing polling cadence.

## Validation and deployment

CI: Ruff, full pytest, Hermes bridge and Docker build. Backend regression
tests exercise privacy, missing/stale state, bounded history, sanitized
values, recovery budget, file immutability and GET-only routing. Frontend
contract checks are static; Docker build checks the compiled overlay.

After merge, update the Termux checkout. Existing Python API processes must
reload the new route and the Office must rebuild the overlay using its
existing staging/rollback procedure. A git pull alone does not activate
either new component. Plan a maintenance window for the API reload; do
not stop trading writers or restart the entire stack just to refresh the
dashboard without reviewing active orders and existing lifecycle controls.

Verify the runtime route after the API is reloaded:

```bash
curl -fsS http://127.0.0.1:8000/runtime-operations | python -m json.tool
```

Rebuild only the Office using the existing command:

```bash
bash scripts/btc-stack.sh office-rebuild
```

Then verify the proxy and open Office > Research Operations > Runtime:

```bash
curl -fsS 'http://127.0.0.1:3000/api/trading-runtime?resource=runtime-operations' | python -m json.tool
```

Compare summary and history against health-status and recovery-status.
Confirm freshness advances, previous incident and recovery records remain,
Thai/English switches, narrow-screen drawer scroll, and no execution or
promotion controls. Compare trading writer PIDs before and after the Office
rebuild. No live Termux or browser acceptance is claimed by CI alone.
