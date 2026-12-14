# Phase 5.9.0.6.3.7 — Safe Legacy Scheduler Retirement & Ownership Activation

## Scope

The prior phase established a cooperative PRoot-only policy, scheduler/job
leases, and legacy PID capture. The operator tested inherited ownership across
Bash/Python in an isolated temporary PRoot gate. Neither that test nor the
earlier diagnostic flock test establishes production pipeline acceptance.

The older scheduler implementation (including the code before the maintenance
phases) has no cooperative SIGTERM safe-point acknowledgement. On the observed
Android host the PRoot candidate's executable is the proot tracer. This phase
therefore distinguishes a narrowly guarded, explicitly confirmed native PIDFD
termination from an operator-controlled retirement of the guest scheduler.
It does not signal a PRoot process, parent shell, process group, Trading Engine,
or other runtime service. There is no SIGKILL or numeric-PID signal fallback.

No live state, evidence, configuration, cron entry, process, policy, or
gate is changed by this PR or its merge.

## Stage model

    NONE -> PREPARED -> ACTIVATED -> ACCEPTED

- NONE: legacy compatibility; no automatic policy change.
- PREPARED: persistent private retirement latch and baseline; cooperating
  new scheduler launches, daily runner admission and Research Resume are
  denied. Native stack scheduler start/stop interlocks use this latch.
  Existing in-memory legacy schedulers cannot be forced to obey it.
- ACTIVATED: policy PROOT_ONLY committed after captured PIDs are proven
  absent, reviewed scope and baseline match, and visible jobs are absent.
  The selected guest may bootstrap in DRAIN only; jobs and Resume still
  blocked.
- ACCEPTED: fresh live owner observation and unchanged baseline checked
  from Native Termux. Research remains DRAIN. Only a subsequent separate
  explicit Research Resume may admit work, with the existing owner/job
  leases and the same configured data/lock scope.
- UNVERIFIED: unreadable/corrupt/missing staged record after latch; fail
  closed. No automatic reset, repair, or fallback.

The read-only ownership status and Hermes3D Runtime Operations projection
include retirement_phase. The dashboard reports evidence, not permission
to stop or restart any process.

## Device acceptance before operational steps

After CI, merge and local regression tests, in Native Termux:

    cd ~/AI_trading_BTC
    python -m app.research.retirement status | python -m json.tool
    bash scripts/research-retirement.sh scope | python -m json.tool
    python -m app.research.cross_environment inspect | python -m json.tool
    python -m app.research.admission status | python -m json.tool

Scope reads the same trusted operator shell configuration as the daily runner
(default PHASE562_CONFIG or HOME/.config/ai_trading_btc/phase562_daily.env).
It reports only checkout/research/lock-parent device-inode identities, the
research directory and lock path, selected-interpreter match, and lock
absence observation. It does not print the full configuration or credentials.

In the existing PRoot research environment, using the same checkout and the
actual trusted configuration intended for the guest scheduler:

    bash scripts/research-retirement.sh guest-scope | python -m json.tool

This writes only a private scope receipt while Research is DRAIN, checks that
the configured pipeline interpreter is exactly the selected guest venv, and
records the boot/time binding. The receipt is valid for preparation for 24
hours on the same boot. The Native and guest directory identities and lock
name must match; paths may differ if they resolve to the same underlying
directories. If the actual research directory/lock is guest-only or the
configuration differs, the Native operation blocks. Do not invent an
alternate lock path, create empty evidence stores, copy datasets to make the
check pass, or change the live runner configuration as a shortcut.

The configuration is trusted operator input, not executable untrusted text.
The operator must verify that both actual legacy launch sources, including
cron/PRoot parent launchers, use the reviewed scope, and that they will not
respawn old code. The software cannot discover every launch source, prove
that all unmanaged writers are absent, or attest arbitrary same-UID code.

## Future explicit operational sequence (not the initial update procedure)

All state-changing commands below are interface contracts for a separately
reviewed maintenance window. Do not execute them merely because CI passed.
Verify actual daily configuration, both environments, lock/descriptor
acceptance, no unmanaged jobs/writers, and the launch-source arrangements
first. Research must already be DRAIN. Do not stop trading or the whole
PRoot instance.

1. From Native Termux, use the existing ownership capture-legacy command
   to obtain a fresh boot-bound capture of every observed same-scope
   scheduler. Then prepare:

       bash scripts/research-retirement.sh prepare --confirm PREPARE_RESEARCH_RETIREMENT

   Requires current candidates matching the captured PID/start, recognized
   invocations, exact default schedule (07:10 Asia/Bangkok, poll 60 seconds),
   no visible children/research jobs or unreadable/changed proc entries,
   idle managed job and scheduler leases, absent reviewed legacy lock,
   no pending trading handoff, and matching guest scope. The existing
   scheduler state must be valid for the default schedule, with no
   leftover temporary scheduler state file. The schedule must not be due
   now or within the next five minutes. A due legacy scheduler is refused
   rather than allowing a race with its old state-write behavior.

   The baseline contains SHA-256 fingerprints of the scheduler state, core
   discovery/OOS/manifest/checkpoint/gate-manifest files, and known optional
   integrity, promotion, milestone and notification state/output files
   (including their absence). Files are opened read-only with bounded
   streaming, regular-file checks, and metadata recheck. Required files
   must exist and nonempty. This is byte-preservation evidence of the
   enumerated files, not a semantic audit or backup of all research data.
   The private latch and record are written atomically under existing
   locks, and the baseline is checked again before subsequent operations.

2. Review the prepared boundary from Native Termux:

       bash scripts/research-retirement.sh review

   Reports baseline equality, not-due schedule and visible captured
   candidates. It does not authorize stopping a process. If the old
   scheduler is due, the scan is incomplete, a lock is held, or evidence
   changed, stop the procedure and review; never clear the lock or edit
   the last-run date.

3. Only after independent operator review and explicit confirmation, the
   native retirement interface is:

       bash scripts/research-retirement.sh retire-native --confirm RETIRE_IDLE_NATIVE_SCHEDULER

   Requires Native Termux Python and supported PIDFD open/send-signal
   APIs. Targets only one tracked captured native Python scheduler with
   exact PID/start/scope, sleeping state and no observed children/jobs.
   Rechecks baseline, schedule and identity while holding idle control/job/
   scheduler locks, then sends SIGTERM via that PIDFD and verifies exit
   and PID absence. It never escalates, signals the PRoot candidate, or
   removes a PID file. Unsupported PIDFD, a zombie/reused PID, timeout,
   or changed evidence blocks. The old process has no cooperative
   acknowledgement; sleep and the not-due schedule are conservative
   observations, not a guaranteed atomic safe point. This is conditional,
   operator-attested termination, not proof of safe stop for arbitrary
   legacy code or all detached jobs.

4. Retire the guest scheduler only using its independently reviewed
   original launch/session's appropriate stop mechanism, after confirming
   a fresh review, no child/job activity and no respawn source. Identify
   the exact guest scheduler before stopping it; if its safe stop boundary
   or launch context cannot be established, do not stop it. This phase
   deliberately does not send a native signal to a PRoot tracer, kill a
   shell/process group, or close a PRoot environment that may contain
   unrelated work. Re-run status/review to observe both captured PIDs
   absent and unchanged files. A missing PID file is never sufficient.

5. Activate from Native Termux:

       bash scripts/research-retirement.sh activate --confirm ACTIVATE_PROOT_AFTER_RETIREMENT

   Both captured schedulers must be absent (ESRCH, same boot), no visible
   competing candidates/jobs, no live/uncertain tracked legacy PID, and
   baseline/scope unchanged. Policy commit reuses the existing selection
   boundary and private policy latch. A crash after committing policy
   but before ACTIVATED can be retried with the same checks. Direct old
   select-proot cannot bypass a prepared retirement record.

6. Start the selected owner in the configured PRoot environment:

       bash scripts/research-retirement.sh bootstrap --confirm START_PROOT_OWNER_IN_DRAIN

   Foreground execution using the existing scheduler, exact configured
   selected venv, bound scope and DRAIN bootstrap. Before acceptance it
   must match the baseline; it must never launch the real daily pipeline.
   Recovery after ACCEPTED requires existing DRAIN/bootstrap checks and
   the same scope, not the historical baseline (research may have run
   after acceptance). No auto-restart, fallback owner, or daemon setup.

7. From Native Termux, confirm a freshly observed new owner, both old PIDs
   absent, no visible jobs/children, unchanged baseline, idle job lease:

       bash scripts/research-retirement.sh accept --confirm ACCEPT_PROOT_OWNER_IN_DRAIN

   Acceptance records ACCEPTED and leaves Research DRAIN. A subsequent
   separate operator-approved Research Resume uses the existing ownership
   verification; accepted runner and pipeline admission also verify the
   configured checkout/data/lock scope and exact guest interpreter.
   Acceptance is not the first actual research job acceptance, proof of
   global writer absence, or a permit to resume Trading.

## Failure and recovery

If any command fails after PREPARED, preserve the retirement/policy records,
locks, original state and evidence. Do not bypass by deleting files, restoring
a previous scheduler date, manually changing ownership or using btc-stop.
Status exposes the recorded stage and captured absence observations. A
supported interrupted activation can be retried after verification. A reboot
during an unaccepted migration, unexpected evidence changes, unreadable
record, or partially written latch/policy requires operator review; no
automatic rollback/rebaseline or recovery that could overwrite evidence.
If the new scheduler exits before acceptance, it may be bootstrapped again
only after the existing offline checks and unchanged baseline. No native
fallback. Trading runtime handoff remains separate and blocked.

## Validation

    python -m pytest tests/test_phase590637_research_retirement.py \
      tests/test_phase590636_research_ownership.py \
      tests/test_phase590635_cross_environment.py \
      tests/test_phase590634_offline_handoff.py \
      tests/test_phase590632_research_quiescence.py \
      tests/test_phase562_daily_scheduler.py -rs
    bash -n scripts/btc-stack.sh
    bash -n scripts/research-retirement.sh

Regression tests exercise shared-scope mismatch, visible jobs/children,
due schedule, captured PID absence, evidence change, durable launch/resume
fences, conditional PIDFD-only native termination with mocked signals,
interrupted activation, bootstrap and acceptance. No real production PID
is signalled by tests. Actual Android PIDFD availability, guest scope and
boot identity mapping, original guest launch/stop mechanism and native
owner acceptance remain device checks. Do not infer safe legacy retirement
from Linux CI alone.
