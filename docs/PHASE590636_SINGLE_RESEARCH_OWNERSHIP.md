# Phase 5.9.0.6.3.6 — Single Research Ownership & Cross-Environment Handoff

## Scope and evidence

The observed Native Termux and PRoot scheduler candidates refer to the same
daily runner and scheduler state inode. The operator's current-interpreter
import smoke tests passed for the PRoot research venv and failed for several
imports on Native Termux. Diagnostic flock observations show matching
device/inode and contention in both environments. Those observations do
not establish production job lease or inherited descriptor interoperability.

This phase adds an explicit opt-in PRoot-only ownership policy for this
checkout. The selected interpreter contract is the observed
/root/ai-trading-research-venv/bin/python and matching sys.prefix. It is not
an adversarial isolation boundary or an attestation of all PRoot internals.
An installation with no ownership policy retains its previous behavior.
No policy is activated, legacy process stopped, order placed, or state/OOS
data modified by merging this change.

## Safe observations and legacy capture

After CI, merge and local regression tests, in Native Termux:

    cd ~/AI_trading_BTC
    python -m app.research.ownership status | python -m json.tool
    python -m app.research.cross_environment inspect | python -m json.tool
    python -m app.research.ownership capture-legacy | python -m json.tool
    python -m app.research.ownership status | python -m json.tool

Capture requires existing Research DRAIN and recognized same-checkout,
same-runner/state-inode scheduler candidates. It stores their PID/start
references and a boot identity privately in the existing gate directory.
It can be performed while the observed legacy schedulers are still alive;
it never sends a terminating signal or authorizes stopping. A capture is
valid for 24 hours on the same boot. Do not expose the private record.
A missing/inaccessible/reused PID is not presumed safely terminated; only
ESRCH on the recorded PID qualifies for the absence observation. The
legacy process scan is positive-only, not a proof of no other writers.

## Ownership policy transition (future offline boundary only)

The existing legacy schedulers cannot adopt the new code in memory. Before
selecting the owner, an operator must independently establish a safe
offline research boundary: review the actual daily config, wait for all
research jobs and their writes to finish, safely retire all previous
schedulers and prevent their launch sources/cron from respawning them,
verify the cross-environment lock tests and intended interpreter. No signal
or automated legacy shutdown is implemented. Do not use btc-stop or PID
file removal as a shortcut. Do not shut down an entire PRoot instance
merely to retire a scheduler.

The following is an interface contract, NOT a command to execute on the
current live duplicate installation:

    python -m app.research.ownership select-proot \
      --confirm LEGACY_RESEARCH_OFFLINE_AND_LOCK_TESTED \
      --research-lock /absolute/reviewed/actual/runner/lock

The lock argument must be the actual LOCK_DIR (or default
RESEARCH_DIR/.phase562_daily.lock) from the trusted configuration. The
transaction requires existing Research DRAIN, no pending trading handoff,
an unconfigured ownership policy, fresh captured references proven absent,
no visible scheduler/job, no live or uncertain tracked scheduler PID,
absent reviewed legacy lock and acquisition of both managed job and
scheduler locks under the control lock. It writes a private
owner-required.json latch then owner-policy.json. If interrupted after
the latch, missing policy fails closed; there is no automatic reset or
fallback. Do not delete or edit either file to bypass review.

The policy does not change Trading DRAIN, Position Store, SL/TP, Accounting,
Research datasets, Promotion Gate or OOS history.

## New scheduler and admission behavior

Once the policy is selected, Native stack start suppresses its scheduler
and reports the externally managed ownership. Native stack stop does not
terminate the externally owned or unverified scheduler. It is not a safe
legacy migration command. Current in-memory native monitors and legacy
schedulers still require adoption; no process is automatically restarted.

The existing scheduler's explicit offline bootstrap is the only allowed
cooperating scheduler invocation under PROOT_ONLY. In the selected PRoot
environment, after the independent offline review and policy selection:

    /root/ai-trading-research-venv/bin/python scripts/run_phase562_termux_scheduler.py \
      --bootstrap-confirm LEGACY_RESEARCH_OFFLINE_CONFIRMED \
      --bootstrap-research-lock /absolute/reviewed/actual/runner/lock

This is a future execution contract, not a current rollout instruction.
It retains Phase 5.9.0.6.3.5 checks, existing state schema, default paths,
import smoke test, and DRAIN bootstrap. It runs in the foreground.
No automatic resume or change to scheduler date/history occurs in DRAIN.

Under PROOT_ONLY, a cooperating Daily Runner must use the selected
interpreter and inherit the live scheduler's locked open file description.
Merely opening the same lock inode is insufficient. The scheduler passes
the descriptor across Bash/Python; run_daily retains its separate job
lease and passes both descriptors to the existing pipeline. Direct cron
and manual runner invocations without the ownership descriptor defer
without starting research. The original ordered research stages remain
unchanged. This does not fence direct invocation of individual unmanaged
research scripts or legacy code already executing. Do not run unmanaged
writers during the transition.

The scheduler publishes bounded private heartbeat metadata on startup and
during its polling loop; conflicting observed schedulers prevent new
iterations. The Native owner status checks the fresh heartbeat, lock
inode/occupancy and matching observed PRoot PID/start/runner/state. This
is evidence of a cooperating owner, not global exclusivity proof. A long
synchronous job may make the heartbeat stale until the next poll, so stale
does not establish process death. No automatic native fallback, kill,
restart, or ownership reassignment occurs.

Research resume, in addition to the existing pending-handoff/job lock
checks, requires a freshly observed PRoot owner under the selected
policy. This check is intended from Native Termux. If the owner exits,
no new cooperating job can be admitted without its lease descriptor.
The requested mode may remain NORMAL, but the admission fence still
applies. Manual recovery requires pausing Research and repeating the
offline bootstrap/acceptance checks with the same selected environment;
the policy and scheduler/OOS state are retained. A stale or reused PID
that cannot be verified remains blocked for operator review. No automated
recovery of a partially written policy is provided.

## Observability

Maintenance inspect/preflight includes research_ownership; the Native
status and updated health monitor distinguish external owner evidence
from the old native PID file. Hermes3D's existing Runtime Operations
GET endpoint and panel show policy and heartbeat freshness only, with
live_owner_verified always false in the dashboard projection. No
control endpoints or permission changes are added. Rebuilding/reloading
the API/Office/monitor is a separate rollout task. No live deployment
performed. The full Trading Runtime handoff remains blocked.

## Validation

    python -m pytest tests/test_phase590636_research_ownership.py \
      tests/test_phase590635_cross_environment.py \
      tests/test_phase590632_research_quiescence.py \
      tests/test_phase562_daily_scheduler.py \
      tests/test_phase590634_offline_handoff.py \
      tests/test_phase59063_guarded_update.py -rs
    bash -n scripts/btc-stack.sh

Tests cover policy latch, capture and live PID refusal, native and
unowned runner denial, real subprocess descriptor inheritance, owner
heartbeat/lease checks, resume interlock and read-only dashboard projection.
CI exercises Linux and simulated PRoot identity, not actual PRoot inherited
descriptors or runtime adoption. The actual configured pipeline interpreter,
cross-environment ownership descriptor inheritance, and real safe legacy
termination still require device acceptance before selecting the owner.
