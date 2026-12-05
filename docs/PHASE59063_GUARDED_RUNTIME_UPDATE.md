# Phase 5.9.0.6.3 — Guarded Runtime Update (native preflight/interlock)

## Scope and deliberate limitation

The previous native restart was an unconditional stop followed by start.
Its stop loop sends signals and removes PID files without proving process
termination. The scheduler may start a research run after an idle observation.
An old engine cannot honor the newly installed entry gate. No safe atomic
handoff exists yet, and a flat snapshot alone is not a restart authorization.

This phase implements the guarded **preflight and refusal interlock**, not
the actual lifecycle transaction. The native `btc-restart` and
`btc-stack.sh restart` commands are deliberately blocked (including NORMAL
mode) until a quiescence/termination protocol is implemented and verified.
There is no force flag or automatic stop, start, rollback, order or resume.
Existing explicit start/stop commands remain for operator/emergency control;
they are not made safe by this phase. Do not use stop/start to bypass the
interlock. Docker lifecycle is unchanged and not covered by this native guard.

## Preflight (after merge)

```bash
cd ~/AI_trading_BTC
bash scripts/btc-stack.sh maintenance-preflight
```

This runs the six existing signed GET probes with credentials loaded from the
usual .env. It also reports the default local stores, orphaned or unreadable
position rows, the requested gate mode, live engine adoption observations
and the daily research lock/child observation. The shell wrapper derives the
lock path from the same trusted PHASE562_CONFIG used by the daily runner.
It does not display configuration values. Missing/unreadable config or
process data remain UNVERIFIED. The command exits nonzero because the full
restart remains blocked; this is not a shell or test failure.

The following are deliberately distinct:

- Exchange checks completed versus account flat. Spot BTC inventory includes
  dust or unrelated holdings; no automatic liquidation.
- DRAIN requested versus each engine actually observing that gate generation.
- Research idle observed versus admission blocked and all jobs quiesced.
- Preflight observations versus authorization to perform a lifecycle action.

The evidence is point-in-time. The selected credentials are not attested to
the running process accounts; manual/external orders, validation API writers
and duplicate processes remain outside this observation. No cached readiness
artifact is accepted as restart permission.

## Runtime adoption

The default watched BTC/USDT H1 Spot and Futures runners publish best-effort
private per-engine observations in the existing maintenance directory.
Each observes the actual gate passed to its engine; publication acquires the
existing nonblocking gate lock and records PID, process start time, mode,
lock/mode file identity and UTC timestamp. It changes neither the mode nor
the entry/exit logic. Busy, absent or invalid gate or write failure never
interrupts the engine's existing exit management. Custom CLI symbol/timeframe
or store paths do not publish default-runtime evidence.

Preflight verifies the existing native PID file, exact script invocation,
checkout, process start, private regular single-link observation, current gate
generation and age (0–180 seconds). Replaced mode files, PID reuse, stale
observations and older processes are UNVERIFIED. A positive observation does
not establish quiescence, uniqueness or future liveness. An existing engine
cannot emit this new marker until it is safely reloaded. Do not force that
reload while a position is open.

## Research observation

The scheduler's exact PID identity and Linux children file are inspected
together with the configured daily runner lock. ACTIVE_CHILD,
ACTIVE_OR_STALE_LOCK and UNVERIFIED block. IDLE_OBSERVED is not a lock or
a guarantee against a newly launched scheduler/cron job. No research lock
is removed, acquired or repaired, and no OOS state is modified.

## Testing and follow-up

```bash
python -m pytest tests/test_phase59063_guarded_update.py tests/test_phase5906_maintenance.py -rs
```

Tests cover stale/PID/generation evidence, missing/unsafe markers, publication
failure, research child/lock, orphaned state and launcher refusal even if
preflight exits zero. GitHub CI and actual Termux /proc support must be
validated. This phase makes no Dashboard/API change; the existing dashboard
continues to conservatively report runtime/research adoption as unverified.

A later guarded handoff must fence all writers, safely prevent new research
admission, prove process termination and state/credential identity, recheck
exchange and local state under the admission fences, and verify recovery and
post-start acceptance. Existing DRAIN remains unchanged.
