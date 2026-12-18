# Phase 5.9.0.6.3.7.1 — Android PIDFD Compatibility & Runtime Recovery

## Incident and scope

The operator observed a halted Baseline and stopped Spot Auto process.
Spot Testnet entry 1829718 had OCO list 60240, with both SELL legs
1829724 and 1829725 EXPIRED and zero executed quantity. The old
protection guard refused PROTECTION_INCOMPLETE. The exact reason why the
exchange expired the list is not established. A later account balance
does not establish ownership of the tracked BTC. Futures had an active
position and the legacy runtime had not adopted the maintenance/writer
leases. Native Termux Python exposed neither PIDFD function.

This phase addresses the diagnostic and containment portion of runtime
recovery. It does not submit replacement OCOs, market exits, reset HALTED,
or authorize a restart. Those actions require a separate verified recovery
boundary; in particular, current price between levels does not prove that
the original SL/TP was never breached. No live operator action or deployment
is performed by the PR.

## Android PIDFD compatibility

The new PIDFD module selects the Python APIs when both exist. On recognized
Native Termux Python only, it otherwise uses Bionic libc pidfd_open and
pidfd_send_signal if both symbols exist. If symbols are missing, it supports
the fixed Linux ARM64 LP64 syscall ABI (open 434, send_signal 424). Other
architectures are refused rather than guessed. See Linux
include/uapi/asm-generic/unistd.h and Android Bionic libc/include/sys/pidfd.h.

Probe on Native Termux, not PRoot:

    python -m app.auto_trading.pidfd

The probe opens a PIDFD for its own subprocess and uses signal 0 only.
The subprocess boundary contains potential Android seccomp termination.
PASS indicates capability on the tested interpreter/kernel at that time,
not authorization to stop a scheduler. UNVERIFIED blocks fallback use.
Native retirement requires a successful matching fallback probe before
the existing PIDFD-only termination path. All preexisting captured PID,
scope, idle schedule, evidence, lock, and exit checks are retained.
No numeric-PID termination fallback, no PRoot tracer signal, and no
SIGKILL escalation are added. Old code still has no cooperative safe-point
acknowledgment.

## Spot protection evidence

After merge and tests, from the actual Native Termux checkout:

    cd ~/AI_trading_BTC
    (
      set -a
      source ./.env
      set +a
      python -m app.execution.spot_protection_recovery \
        --order-id 1829718 --order-list-id 60240
    )

This is the read-only incident audit. IDs above are operator-observed
incident values, not hardcoded production targets. The CLI uses the
existing Spot Testnet broker and fixed Baseline BTC/USDT store scope.
It verifies the original local OPEN fixed-level record, a matching
finalized BUY attempt and HALTED state, exact entry order/fills, net base
quantity after commissions and lot-size normalization, exact OCO list
and its two terminal leg identities, prices, quantities, individual fill
history and zero execution/quote quantities. It checks bounded symbol
order history from the entry, other SELL or replacement history, open
orders/lists, free and locked BTC, and current Testnet ticker relative to
the original normalized protection levels. It re-reads local files to
detect a changed snapshot. Invalid or missing evidence blocks; a history
page at its limit is not assumed complete. Independent GET observations
are not atomic and cannot establish absence of detached/external writers,
unreported historical activity, or account continuity.

EXPIRED_ZERO_FILL_OBSERVED is positive evidence about the specified OCO.
SL_BREACHED_NOW or TP_BREACHED_NOW identifies an observed present price
condition; it is not a confirmed execution or evidence of the first
historical breach. BETWEEN_LEVELS_NOW does not authorize rearming. Funds
covering quantity are not proof that those funds belong to the strategy.
The CLI always reports rearm_authorized, halt_reset_authorized,
restart_authorized, order_sent and state_mutated as false. Even a complete
diagnostic returns EVIDENCE_OBSERVED_REVIEW_REQUIRED, not a trading permit.

Manual fresh-protection mode now refuses when the entry's bounded order
history is missing, malformed, at its limit, or contains protective
history. It does not create a replacement OCO from the expired case.
The existing automatic reconciler/guard and accounting rules are not
weakened. Do not bypass with a raw place_oco call or delete an order
attempt/history to force admission.

## Shared Spot fault containment

The existing multi-strategy runner checks all shared Spot strategy states
before each strategy executes. HALTED, unresolved attempts, or unreadable
state fence both strategies. On AutoTradingHalted, watch mode remains alive
in a latched diagnostic state instead of exiting solely on that exception.
Subsequent polls emit SPOT_MARKET_BLOCKED for each strategy; no strategy
execution, trade-path write, or fill reconciliation is attempted on the
blocked cycle. An unexpected check error stops the rest of that cycle;
the next cycle rechecks all strategy states. One-shot mode retains a
nonzero failure exit. Runtime health treats SPOT_MARKET_BLOCKED as
ENGINE_ATTENTION. A live process is not proof that it can trade.

The shared-inventory safety gate is deliberately retained rather than
letting the other long strategy independently trade through a protection
incident. This is fault containment, not independent exposure isolation
or automatic recovery. Legacy running code does not adopt these changes
retroactively. Do not start/restart a production runner merely to observe
this behavior. A new process must still satisfy all existing lifecycle
checks; no new restart command is introduced.

## Validation

    python -m pytest \
      tests/test_phase5906371_runtime_recovery.py \
      tests/test_phase590637_research_retirement.py \
      tests/test_phase590636_research_ownership.py \
      tests/test_spot_testnet_protection.py \
      tests/test_spot_testnet_protection_reconciliation.py \
      tests/test_spot_testnet_protection_guard.py \
      tests/test_auto_trading.py -rs

Linux tests simulate exact expired OCO evidence, invalid/missing/partial
fills, other exit history, open lists, price boundaries, bounded history,
no local write, manual duplicate-history refusal, shared-Spot halt
containment and PIDFD selection/fallback behavior. Real PIDFD self-test
uses only signal 0. Android device probe is still mandatory. No Binance
order, live process signal, OCO replacement, HALTED reset, OOS mutation,
or research ownership activation is part of this phase's acceptance.
