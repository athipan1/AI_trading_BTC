from __future__ import annotations

import argparse
import logging
import os
import signal
import subprocess
from pathlib import Path
from threading import Event

from app.auto_trading.maintenance import HANDOFF_PENDING, ROOT
from app.research.admission import DEFERRED, RESEARCH_GATE_DIR, ResearchAdmission
from app.research.cross_environment import (
    CONFIRM,
    RUNNER,
    STATE,
    dependency_check,
    legacy_lock_absent,
    startup_blockers,
)
from app.research.daily_scheduler import DailyResearchScheduler, DailySchedulerConfig
from app.research.ownership import OWNER_FD, policy, publish_heartbeat, retirement_phase, scheduler_allowed
from app.research.retirement import bootstrap_scope_allowed


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Persistent Phase 5.6.2/5.6.3 daily scheduler for Termux/PRoot runtimes."
    )
    parser.add_argument(
        "--runner",
        default="scripts/run_phase562_daily.sh",
        help="Path to the existing Phase 5.6.2 daily runner.",
    )
    parser.add_argument(
        "--state",
        default="runtime/phase562_daily_scheduler_state.json",
        help="Scheduler state file used to guarantee at most one successful run per local day.",
    )
    parser.add_argument("--timezone", default="Asia/Bangkok")
    parser.add_argument("--hour", type=int, default=7)
    parser.add_argument("--minute", type=int, default=10)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument(
        "--once",
        action="store_true",
        help="Evaluate the schedule once and exit. Useful for smoke tests.",
    )
    parser.add_argument(
        "--bootstrap-confirm", default="", help="Explicit offline research bootstrap confirmation.",
    )
    parser.add_argument("--bootstrap-research-lock", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    scheduler = DailyResearchScheduler(
        DailySchedulerConfig(
            timezone=args.timezone,
            run_hour=args.hour,
            run_minute=args.minute,
            poll_seconds=args.poll_seconds,
        )
    )
    runner = Path(args.runner)
    state = Path(args.state)
    stop = Event()

    def request_stop(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    gate = ResearchAdmission(RESEARCH_GATE_DIR)
    bootstrap = bool(args.bootstrap_confirm)
    if bootstrap and (
        args.bootstrap_confirm != CONFIRM or args.once
        or runner.resolve() != ROOT / RUNNER or state.resolve() != ROOT / STATE
    ):
        logging.error('Research bootstrap confirmation or scope invalid')
        return DEFERRED
    if not scheduler_allowed(gate, bootstrap=bootstrap):
        logging.error("Research scheduler ownership denied")
        return DEFERRED
    blockers = startup_blockers(ROOT, os.getpid(), bootstrap=bootstrap)
    if blockers:
        logging.error('Research scheduler startup blocked: %s', ','.join(blockers))
        return DEFERRED
    if bootstrap and gate.report()["managed_admission_quiesced"] is not True:
        logging.error("Research bootstrap requires existing DRAIN and idle managed job")
        return DEFERRED
    if bootstrap and not dependency_check()["imports_ok"]:
        logging.error('Research bootstrap interpreter imports failed')
        return DEFERRED
    with gate.scheduler_descriptor(bootstrap=bootstrap) as owner_fd:
        if owner_fd is None:
            logging.error("Research scheduler lease unavailable")
            return DEFERRED
        blockers = startup_blockers(ROOT, os.getpid(), bootstrap=bootstrap)
        if blockers:
            logging.error('Research scheduler startup blocked: %s', ','.join(blockers))
            return DEFERRED
        if bootstrap:
            try:
                state_ok = (
                    state.is_file()
                    and scheduler.load_state(state).get("schema_version") == scheduler.STATE_SCHEMA_VERSION
                )
                pending = ROOT / "state" / "maintenance" / HANDOFF_PENDING
                try:
                    pending.lstat()
                except FileNotFoundError:
                    pending_exists = False
                else:
                    pending_exists = True
            except (OSError, ValueError, RuntimeError):
                logging.error("Research bootstrap state unverified")
                return DEFERRED
            if (
                gate.report()["managed_admission_quiesced"] is not True
                or not legacy_lock_absent(args.bootstrap_research_lock)
                or not state_ok or pending_exists
            ):
                logging.error("Research bootstrap requires DRAIN, clear legacy lock and verified state")
                return DEFERRED
            logging.info("Research bootstrap admitted in DRAIN; PID=%s; no automatic resume", os.getpid())
        if stop.is_set():
            return 0
        if retirement_phase(gate) != "NONE" and not bootstrap_scope_allowed(
            gate, ROOT, args.bootstrap_research_lock,
        ):
            logging.error("Research retirement bootstrap scope or baseline unverified")
            return DEFERRED
        managed = policy(gate) == "PROOT_ONLY"
        if managed:
            try:
                publish_heartbeat(gate, owner_fd)
            except (OSError, ValueError, NotImplementedError):
                logging.error("Research owner heartbeat unavailable")
                return DEFERRED

        def can_run() -> bool:
            if managed:
                if policy(gate) != "PROOT_ONLY" or startup_blockers(ROOT, os.getpid()):
                    return False
                publish_heartbeat(gate, owner_fd)
            return retirement_phase(gate) in ("NONE", "ACCEPTED") and gate.status() == "NORMAL"

        def execute_owned(command: list[str]) -> int:
            env = {**os.environ, OWNER_FD: str(owner_fd)}
            result = subprocess.run(command, env=env, pass_fds=(owner_fd,), check=False)
            return result.returncode

        if args.once:
            if not can_run():
                return DEFERRED
            result = scheduler.run_once(runner=runner, state_path=state)
            print(result)
            return 0 if result in {"SUCCESS", "NOT_DUE"} else DEFERRED if result == "DEFERRED" else 1
        scheduler.run_forever(
            runner=runner, state_path=state, stop=stop, can_run=can_run,
            executor=execute_owned if managed else None,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
