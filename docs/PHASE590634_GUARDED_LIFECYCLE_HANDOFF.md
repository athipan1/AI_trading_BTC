# Phase 5.9.0.6.3.4 — Guarded Lifecycle Handoff Execution (offline core startup)

## Scope and critical limitation

This phase implements a real, explicitly confirmed **offline core-writer
startup transaction**, not an automatic legacy shutdown or full-stack restart.
It starts only Spot Auto, Futures Short and Spot Monitor, using the launcher's
fixed default commands. The API and Research Scheduler must also be offline
before execution and remain offline afterward. Hermes3D/sidecar/exporter/health
services are not restarted by this command. Native full restart stays blocked.

A pre-upgrade engine can submit a new order after a flat snapshot and cannot
acknowledge a cooperative stop at a transaction boundary. The tool therefore
never sends a terminating signal, freezes a process, closes a position,
cancels an order, sells BTC, changes trading/research mode, or calls legacy
stop/start. Do not use btc-stop, a signal, PID-file deletion or credential
revocation as a shortcut to satisfy the offline requirement. There is no
automatic legacy termination path in this phase. The current live legacy
processes cannot be migrated by this transaction until an independently
safe offline boundary has been established.

## Capture and status (safe on the running host)

After merge and tests:

```bash
cd ~/AI_trading_BTC
bash scripts/btc-stack.sh maintenance-handoff-capture | python -m json.tool
bash scripts/btc-stack.sh maintenance-handoff-status | python -m json.tool
```

Capture records the five tracked process references (PID/start time) with
the existing process identity and credential-match checks, and verifies
default launcher arguments. It writes a private atomic capture in the
existing maintenance directory. It does not stop or restart a process.
Capture requires a readable Linux boot ID, a valid existing maintenance
gate and current shell credentials matching the tracked trading processes.
A capture expires after 24 hours, is bound to the boot and contains a private
salted credential equality binding; no key, secret or binding is returned
by the CLI. Do not share the capture file. A changed credential or unsupported
boot-ID interface blocks execution. Termux support must be tested on the host.

Status reports whether captured PIDs are proven absent, changed PID files,
visible known writer processes and any pending transaction. A missing PID
file alone is never sufficient. Only ESRCH from a signal-zero existence
probe qualifies as absent; reused, live, zombie or inaccessible PIDs block.
Process discovery is positive-only; Android proc visibility and custom
external writers prevent proof of global absence. Capture is not permission
to stop anything. Status returns exit code 1 by design.

## Guarded offline execution

The following is an interface contract for a future independently verified
offline maintenance window, **not a command to run on the currently live
legacy installation**.

```text
bash scripts/btc-stack.sh maintenance-handoff-start \
  --confirm OFFLINE_TESTNET_WRITERS_CONFIRMED \
  [--accept-free-btc EXACT_REVIEWED_AMOUNT]
```

The confirmation explicitly attests that the operator has independently
verified all legacy/unmanaged/manual writers and research jobs are safely
offline, the intended Testnet account scope is unchanged, and no concurrent
manual launch or external trading will occur. The program cannot establish
these facts on its own. Free BTC requires exact explicit review; locked BTC,
open orders, Futures exposure, incomplete probes, unverified local state or
validation store, and unsupported config all block. No automatic liquidation
or dust classification is performed.

Execution serializes against the guarded native launcher and another handoff.
It checks the captured five PIDs and visible writer processes, supported
default configuration and disabled validation trade setting, then holds the
Trading entry lock, Research control/job lease and both market writer leases
while rechecking live Exchange and local state. Research must be DRAIN and
the legacy runner lock absent. The existing Trading Gate must already be
DRAIN. No cached observation authorizes startup.

Before starting anything, a private persistent handoff.pending marker is
written. Core writers are launched with fixed argv and the same environment,
append-only logs and recorded PID files; existing market locks are then
released so the new processes can emit adoption evidence. The transaction
verifies new PID identity, credential equality, singleton lease owner and
both Engine DRAIN observations; it performs a fresh Exchange/local recheck
and a final scope/identity observation. A successful receipt reports
STARTED_IN_DRAIN, not restart authorization or complete runtime health.
Both gates remain DRAIN. The API and Research Scheduler are deliberately
not started by this operation, and full post-start acceptance is separate.

A partial launch, failed validation or interrupted transaction retains the
pending marker and records a failure/partial receipt when possible. Both
Trading and Research resume and the ordinary native start command refuse
while pending. No automatic retry, termination, rollback or marker deletion
is attempted on failure. Do not manually remove the marker to bypass review.
A subsequent recovery phase must reconcile actual processes and exchange
state before allowing recovery. Explicit emergency stop remains outside the
protocol and is not a safe handoff tool. Docker lifecycle is unchanged.

This is a cooperative same-checkout protocol, not an adversarial same-UID
security boundary, proof of effective account identity, global writer
exclusivity or atomic Exchange snapshot. Direct entrypoint invocation,
unmanaged writers and manual external actions are outside the launcher lock.
No live deployment or lifecycle action was performed by this PR.

## Validation

```bash
python -m pytest tests/test_phase590634_offline_handoff.py \
  tests/test_phase590633_writer_handoff.py \
  tests/test_phase590632_research_quiescence.py \
  tests/test_phase59063_guarded_update.py \
  tests/test_phase5906_maintenance.py -rs
bash -n scripts/btc-stack.sh
```

Tests exercise private capture and credential/boot binding, live PID refusal,
exact free-BTC review and locked inventory refusal, fenced startup, partial
failure, pending interlocks, post-start failure and fixed process invocation
with mocked launches. Real host boot ID, process discovery, child startup,
adoption latency and post-start acceptance are not established by mocks.
CI must pass before merge. Do not execute the offline startup on the current
live installation.
