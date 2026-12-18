"""Guarded offline core-writer startup. Never terminates a legacy process.

A capture is not a stop permit. The operator must establish an independent
offline boundary; this tool refuses all live or uncertain captured PIDs.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.auto_trading.exchange_readiness import configured_brokers, observe
from app.auto_trading.historical_orphan_integrity import inspect_positions
from app.auto_trading.legacy_handoff import (
    FUTURES_KEYS,
    PROCESSES,
    SPOT_KEYS,
    handoff_observation,
    inventory_review,
    validation_store_observation,
)
from app.auto_trading.maintenance import (
    HANDOFF_PENDING,
    ROOT,
    SPOT_RECOVERY_PENDING,
    MaintenanceGate,
    local_state,
)
from app.auto_trading.runtime_adoption import ENGINES, adoption_status
from app.auto_trading.writer_lease import writer_lease
from app.config import Settings
from app.integrations.hermes3d.runtime_operations import (
    MAINTENANCE_COUNT_KEYS,
    private_directory,
    private_read,
    timestamp,
)
from app.notifications.cutover import bounded_read
from app.research.admission import LEASE, ResearchAdmission
from app.research.cross_environment import scan as research_process_scan

CAPTURE = "offline-capture.json"
PENDING = HANDOFF_PENDING
RECEIPT = "handoff-receipt.json"
CONFIRM = "OFFLINE_TESTNET_WRITERS_CONFIRMED"
COMMANDS = {
    "spot-auto": ("scripts/run_binance_testnet_auto.py", "--watch", "--confirm", "BINANCE_TESTNET_AUTO"),
    "futures-short": (
        "scripts/run_binance_futures_testnet_short.py", "--watch", "--confirm",
        "BINANCE_FUTURES_TESTNET_SHORT",
    ),
    "spot-monitor": ("scripts/monitor_binance_testnet_positions.py", "--watch"),
}
CREDENTIAL_ROLES = frozenset((*COMMANDS, "trading-runtime"))
MAX_CAPTURE_AGE = 86400
MAX_PROBE_SECONDS = 120


class Blocked(RuntimeError):
    """Fixed diagnostic; never expose raw exchange or environment data."""


def atomic_json(directory: Path, name: str, data: dict[str, Any]) -> None:
    with private_directory(directory) as dir_fd:
        fd, path = tempfile.mkstemp(prefix=".handoff-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(Path(path).name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            os.fsync(dir_fd)
        finally:
            Path(path).unlink(missing_ok=True)


def read_private_json(directory: Path, name: str) -> dict[str, Any]:
    with private_directory(directory) as dir_fd:
        with private_read(dir_fd, name) as fd:
            with os.fdopen(os.dup(fd), "rb") as stream:
                raw = stream.read(16385)
    if len(raw) > 16384:
        raise Blocked("ARTIFACT_OVERSIZED")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise Blocked("ARTIFACT_INVALID")
    return data


def boot_identity() -> str:
    try:
        value = bounded_read(Path("/proc/sys/kernel/random/boot_id"), 64).decode("ascii").strip()
    except (OSError, ValueError, UnicodeError) as exc:
        raise Blocked("BOOT_ID_UNVERIFIED") from exc
    if len(value) != 36 or any(c not in "0123456789abcdef-" for c in value):
        raise Blocked("BOOT_ID_UNVERIFIED")
    return value


def credential_binding(salt: str) -> str:
    """Private salted equality binding, never emitted by CLI or receipts."""
    values = [os.environ.get(key, "").strip() for key in (*SPOT_KEYS, *FUTURES_KEYS)]
    if any(not value for value in values):
        raise Blocked("CREDENTIALS_UNAVAILABLE")
    payload = json.dumps(values, separators=(",", ":")).encode()
    return hmac.new(hashlib.sha256(payload).digest(), salt.encode("ascii"), hashlib.sha256).hexdigest()


def valid_reference(row: object) -> bool:
    if not isinstance(row, dict):
        return False
    pid, start = row.get("pid"), row.get("start")
    return (
        type(pid) is int and 1 < pid <= 2**31 - 1
        and isinstance(start, str) and start.isascii() and start.isdigit() and len(start) <= 32
    )


def default_invocation(root: Path, name: str, pid: int) -> bool:
    """Only the launcher's managed default scope, not arbitrary CLI store overrides."""
    try:
        args = bounded_read(Path("/proc") / str(pid) / "cmdline", 65536).rstrip(b"\0").split(b"\0")
        script = PROCESSES[name]
        tokens = {os.fsencode(script), os.fsencode(root / script)}
        offsets = [i for i, value in enumerate(args) if value in tokens]
        if len(offsets) != 1:
            return False
        tail = args[offsets[0] + 1:]
        if name == "spot-monitor":
            return (
                len(tail) == 3 and tail[:2] == [b"--watch", b"--interval-seconds"]
                and tail[2].isdigit() and len(tail[2]) <= 9 and int(tail[2]) >= 5
            )
        if name in COMMANDS:
            return tail == [os.fsencode(value) for value in COMMANDS[name][1:]]
        if name == "trading-runtime":
            return tail == [b"uvicorn", b"app.api.main:app", b"--host", b"0.0.0.0", b"--port", b"8000"]
        return tail == [
            b"--runner", b"scripts/run_phase562_daily.sh",
            b"--state", b"runtime/phase562_daily_scheduler_state.json",
            b"--timezone", b"Asia/Bangkok", b"--hour", b"7", b"--minute", b"10", b"--poll-seconds", b"60",
        ]
    except (OSError, ValueError, TypeError):
        return False


def capture(root: Path, directory: Path) -> dict[str, Any]:
    processes = handoff_observation(root, Path("/proc"))["processes"]
    if any(
        not valid_reference(processes.get(name))
        or processes[name].get("identity") != "TRACKED_PROCESS_OBSERVED"
        for name in PROCESSES
    ):
        raise Blocked("LEGACY_IDENTITY_UNVERIFIED")
    if not all(default_invocation(root, name, processes[name]["pid"]) for name in PROCESSES):
        raise Blocked("LEGACY_SCOPE_UNVERIFIED")
    if any(processes[name].get("initial_credentials") != "MATCH" for name in CREDENTIAL_ROLES):
        raise Blocked("INITIAL_CREDENTIALS_UNVERIFIED")
    refs = {name: {key: processes[name][key] for key in ("pid", "start")} for name in PROCESSES}
    if len({row["pid"] for row in refs.values()}) != len(refs):
        raise Blocked("DUPLICATE_PID")
    salt = secrets.token_hex(32)
    record = {
        "schema_version": 1, "boot_id": boot_identity(),
        "captured_at": datetime.now(UTC).isoformat(), "references": refs,
        "salt": salt, "credential_binding": credential_binding(salt),
    }
    current = handoff_observation(root, Path("/proc"))["processes"]
    if any(
        not valid_reference(current.get(name)) or current[name]["pid"] != refs[name]["pid"]
        or current[name]["start"] != refs[name]["start"]
        for name in PROCESSES
    ) or any(current[name].get("initial_credentials") != "MATCH" for name in CREDENTIAL_ROLES):
        raise Blocked("LEGACY_IDENTITY_CHANGED")
    atomic_json(directory, CAPTURE, record)
    return {"status": "CAPTURED", "references": refs, "stop_authorized": False, "restart_authorized": False}


def load_capture(directory: Path) -> dict[str, Any]:
    data = read_private_json(directory, CAPTURE)
    stamp = timestamp(data.get("captured_at"))
    refs = data.get("references")
    if (
        type(data.get("schema_version")) is not int or data["schema_version"] != 1
        or stamp is None or not 0 <= (datetime.now(UTC) - stamp).total_seconds() <= MAX_CAPTURE_AGE
        or data.get("boot_id") != boot_identity()
        or not isinstance(refs, dict) or set(refs) != set(PROCESSES)
        or not all(valid_reference(row) for row in refs.values())
        or len({row["pid"] for row in refs.values()}) != len(refs)
    ):
        raise Blocked("CAPTURE_INVALID_OR_STALE")
    salt, binding = data.get("salt"), data.get("credential_binding")
    if not isinstance(salt, str) or len(salt) != 64 or not salt.isascii() or not isinstance(binding, str):
        raise Blocked("CAPTURE_INVALID")
    if not hmac.compare_digest(binding, credential_binding(salt)):
        raise Blocked("CREDENTIALS_CHANGED")
    return refs


def pid_absent(pid: int) -> bool:
    """Only ESRCH qualifies. Reused, zombie, inaccessible or live PIDs block."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, ValueError, OverflowError):
        return False
    return False


def offline_blockers(root: Path, refs: dict[str, Any]) -> list[str]:
    reasons = []
    for name in refs:
        pid = refs[name]["pid"]
        path = root / "runtime/pids" / (name + ".pid")
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                raise ValueError("unsafe pid file")
            raw = bounded_read(path, 32).strip()
            if raw != str(pid).encode("ascii"):
                reasons.append("PID_FILE_CHANGED:" + name)
        except FileNotFoundError:
            pass  # captured PID still has to be proven absent
        except (OSError, ValueError):
            reasons.append("PID_FILE_UNREADABLE:" + name)
        if not pid_absent(pid):
            reasons.append("PID_NOT_PROVEN_ABSENT:" + name)
    return reasons


def visible_conflicts(root: Path, allowed_pids: set[int] | None = None) -> list[str]:
    """Positive-only discovery; Android proc visibility cannot prove global absence."""
    scripts = {
        *(value[0] for value in COMMANDS.values()),
        "scripts/run_phase562_termux_scheduler.py", "scripts/run_phase562_daily.sh",
        "scripts/run_phase562_daily_pipeline.sh", "scripts/run_binance_testnet_order.py",
        "scripts/manage_spot_testnet_protection.py", "scripts/reconcile_spot_testnet_protection.py",
        "scripts/quarantine_spot_testnet_orphan.py",
    }
    tokens = {os.fsencode(value) for value in scripts} | {
        os.fsencode(root / value) for value in scripts
    } | {b"app.api.main:app"}
    found = []
    try:
        for directory in Path("/proc").iterdir():
            if not directory.name.isdigit() or int(directory.name) == os.getpid():
                continue
            if allowed_pids is not None and int(directory.name) in allowed_pids:
                continue
            try:
                args = bounded_read(directory / "cmdline", 65536).split(b"\0")
            except (OSError, ValueError):
                continue
            if tokens.intersection(args) or (b"app.research.admission" in args and b"run" in args):
                found.append("VISIBLE_WRITER_PROCESS:" + directory.name)
    except OSError:
        return ["PROC_SCAN_UNAVAILABLE"]
    research = research_process_scan(root)
    if not research["scan_available"]:
        return ["PROC_SCAN_UNAVAILABLE"]
    pids = {row["pid"] for row in research["schedulers"]} | set(research["visible_job_pids"])
    found.extend(
        "VISIBLE_WRITER_PROCESS:" + str(pid)
        for pid in pids if pid != os.getpid() and pid not in (allowed_pids or set())
    )
    return sorted(set(found))


def lock_absent(path: Path | None) -> bool:
    if path is None or not path.is_absolute():
        return False
    try:
        if path.parent.resolve(strict=True) != path.parent or not path.parent.is_dir():
            return False
        try:
            path.lstat()
        except FileNotFoundError:
            return path.parent.is_dir()
        return False
    except (OSError, ValueError, RuntimeError):
        return False


def flat_blockers(
    exchange: dict[str, Any], inventory: dict[str, Any], local: dict[str, Any],
    integrity: dict[str, Any], validation: dict[str, Any], accepted_free: Decimal | None,
) -> list[str]:
    reasons = []
    if any(type(exchange.get(key)) is not int or exchange[key] != 0 for key in MAINTENANCE_COUNT_KEYS):
        reasons.append("EXCHANGE_NOT_FLAT_OR_UNVERIFIED")
    if local.get("local_state_clear") is not True:
        reasons.append("LOCAL_STATE_NOT_CLEAR")
    if integrity.get("orphaned_clear") is not True:
        reasons.append("ORPHAN_INTEGRITY_UNVERIFIED")
    if (
        validation.get("status") != "OBSERVED" or type(validation.get("unresolved")) is not int
        or validation["unresolved"] != 0
    ):
        reasons.append("VALIDATION_STORE_NOT_CLEAR")
    try:
        if not all(isinstance(inventory.get(key), str) for key in ("btc_free", "btc_locked")):
            raise ValueError("inventory format")
        free, locked = Decimal(inventory["btc_free"]), Decimal(inventory["btc_locked"])
        present = exchange.get("spot_btc_inventory")
        if (
            not free.is_finite() or not locked.is_finite() or free < 0 or locked != 0
            or inventory.get("status") != ("FREE_BTC" if free else "NONE")
            or type(present) is not bool or present != bool(free)
        ):
            raise ValueError("inventory not consistent")
        if free and accepted_free != free:
            reasons.append("FREE_BTC_REVIEW_REQUIRED")
        if accepted_free is not None and accepted_free != free:
            reasons.append("FREE_BTC_CHANGED")
    except (KeyError, TypeError, ValueError, InvalidOperation):
        reasons.append("SPOT_INVENTORY_LOCKED_OR_UNVERIFIED")
    return reasons


def fresh_flat(root: Path, accepted_free: Decimal | None) -> list[str]:
    started = time.monotonic()
    spot, futures = configured_brokers()
    exchange = observe(spot, futures)
    inventory = inventory_review(spot)
    reasons = flat_blockers(
        exchange, inventory, local_state(root / "state"),
        inspect_positions(root / "state"), validation_store_observation(root), accepted_free,
    )
    if time.monotonic() - started > MAX_PROBE_SECONDS:
        reasons.append("EXCHANGE_PROBE_EXPIRED")
    return reasons


def config_supported(root: Path) -> bool:
    settings = Settings(_env_file=root / ".env")
    return (
        not settings.phase41_validation_trade_enabled
        and settings.phase41_validation_position_store == "state/phase41-validation-positions.json"
        and settings.symbol == "BTC/USDT" and settings.timeframe == "1h"
        and settings.hermes3d_event_journal == "state/hermes3d-events.jsonl"
        and settings.hermes3d_spot_position_store == "state/binance-testnet-positions.json"
        and settings.hermes3d_futures_position_store == "state/binance-futures-testnet-short-positions.json"
        and settings.hermes3d_baseline_state_store == "state/binance-testnet-auto-baseline.json"
        and settings.hermes3d_triple_ema_state_store == "state/binance-testnet-auto-triple-ema.json"
        and settings.hermes3d_futures_short_state_store == "state/binance-futures-testnet-short-auto.json"
    )


@contextmanager
def lifecycle_lock(directory: Path) -> Iterator[None]:
    # Serialize captures/execution; no mode file creation or rewrite.
    gate = MaintenanceGate(directory)
    with gate._lock():
        # Do not hold the trading entry lock over the entire post-start observation.
        # This function is only used to create/open a dedicated lifecycle lock.
        fd = gate._open_private("handoff.lock", os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def require_no_pending(directory: Path) -> None:
    for name in (PENDING, SPOT_RECOVERY_PENDING):
        try:
            with private_directory(directory) as dir_fd:
                with private_read(dir_fd, name):
                    raise Blocked("PREVIOUS_HANDOFF_PENDING" if name == PENDING else "SPOT_RECOVERY_PENDING")
        except FileNotFoundError:
            continue


def launch(root: Path, name: str) -> int:
    """Fixed argv, existing env, append-only logs; never invoke legacy stop/start."""
    args = list(COMMANDS[name])
    if name == "spot-monitor":
        interval = int(os.environ.get("BTC_TESTNET_MONITOR_INTERVAL_SECONDS", "30"))
        if interval < 5:
            raise Blocked("MONITOR_INTERVAL_INVALID")
        args.extend(("--interval-seconds", str(interval)))
    pid_dir, log_dir = root / "runtime/pids", root / "runtime/logs"
    for directory in (pid_dir, log_dir):
        directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve(strict=True) != directory:
            raise Blocked("RUNTIME_PATH_UNSAFE")
    path = pid_dir / (name + ".pid")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
    log_fd = os.open(log_dir / (name + ".log"), flags, 0o600)
    with os.fdopen(log_fd, "ab") as log:
        info = os.fstat(log.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise Blocked("LOG_FILE_UNSAFE")
        child = subprocess.Popen(
            [sys.executable, *args], cwd=root,
            env={**os.environ, "PYTHONPATH": str(root), "PYTHONUNBUFFERED": "1"},
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
        )
    fd, temporary = tempfile.mkstemp(prefix=".handoff-pid-", dir=pid_dir)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(str(child.pid) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return child.pid


def post_start(root: Path, directory: Path, launched: dict[str, int]) -> bool:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        observed = handoff_observation(root, Path("/proc"))["processes"]
        if all(
            observed[name].get("pid") == pid
            and observed[name].get("identity") == "TRACKED_PROCESS_OBSERVED"
            and observed[name].get("writer_lease_observed") is True
            and observed[name].get("initial_credentials") == "MATCH"
            for name, pid in launched.items()
        ) and all(
            adoption_status(root, directory, Path("/proc"), name, now=datetime.now(UTC)) == "DRAIN_OBSERVED"
            for name in ENGINES
        ):
            return True
        time.sleep(1)
    return False


def execute(
    root: Path, directory: Path, research_lock: Path | None, accepted_free: Decimal | None,
) -> dict[str, Any]:
    """Actual startup only from a confirmed offline boundary; never kills or resumes."""
    launched: dict[str, int] = {}
    pending = False
    try:
        with lifecycle_lock(directory):
            require_no_pending(directory)
            refs = load_capture(directory)
            reasons = offline_blockers(root, refs) + visible_conflicts(root)
            if reasons:
                return {"status": "BLOCKED", "blockers": reasons, "launched": {}}
            if not config_supported(root):
                raise Blocked("CONFIG_SCOPE_UNSUPPORTED")
            trading = MaintenanceGate(directory)
            research = ResearchAdmission(root / "state" / "research-maintenance")
            with ExitStack() as stack:
                stack.enter_context(trading._lock())
                if trading._read_mode() != "DRAIN":
                    raise Blocked("TRADING_DRAIN_REQUIRED")
                stack.enter_context(research._lock())
                if research._read_mode() != "DRAIN" or not lock_absent(research_lock):
                    raise Blocked("RESEARCH_DRAIN_OR_LEGACY_LOCK_UNVERIFIED")
                job_fd = research._open_private(LEASE, os.O_RDWR)
                stack.callback(os.close, job_fd)
                fcntl.flock(job_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for market in ("spot", "futures"):
                    acquired = stack.enter_context(
                        writer_lease(market, directory=root / "state" / "trading-writers"),
                    )
                    if not acquired:
                        raise Blocked("MARKET_WRITER_BUSY_OR_UNAVAILABLE")
                reasons = (
                    fresh_flat(root, accepted_free) + offline_blockers(root, refs) + visible_conflicts(root)
                )
                if reasons:
                    return {"status": "BLOCKED", "blockers": reasons, "launched": {}}
                if not lock_absent(research_lock):
                    raise Blocked("RESEARCH_LOCK_CHANGED")
                atomic_json(directory, PENDING, {"schema_version": 1, "status": "STARTING"})
                pending = True
                for name in COMMANDS:
                    launched[name] = launch(root, name)
                    atomic_json(directory, RECEIPT, {"status": "STARTING", "launched": launched})
            # Let new engines acquire market/entry leases and emit live adoption.
            if not post_start(root, directory, launched):
                raise Blocked("POST_START_ADOPTION_UNVERIFIED")
            if trading.status() != "DRAIN" or research.report()["managed_admission_quiesced"] is not True:
                raise Blocked("GATE_CHANGED")
            reasons = fresh_flat(root, accepted_free)
            if reasons:
                raise Blocked("POST_START_STATE_NOT_CLEAR")
            remaining = {name: row for name, row in refs.items() if name not in COMMANDS}
            if (
                offline_blockers(root, remaining) or visible_conflicts(root, set(launched.values()))
                or not lock_absent(research_lock) or not post_start(root, directory, launched)
            ):
                raise Blocked("POST_START_SCOPE_CHANGED")
            result = {"status": "STARTED_IN_DRAIN", "launched": launched, "blockers": []}
            atomic_json(directory, RECEIPT, result)
            with trading._lock():
                if trading._read_mode() != "DRAIN":
                    raise Blocked("GATE_CHANGED")
                (directory / PENDING).unlink()
            return result
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, NotImplementedError) as exc:
        reason = str(exc) if isinstance(exc, Blocked) else "HANDOFF_UNAVAILABLE"
        result = {
            "status": "FAILED_REVIEW_REQUIRED" if pending else "BLOCKED",
            "blockers": [reason], "launched": launched,
        }
        if pending:
            try:
                atomic_json(directory, RECEIPT, result)
            except (OSError, ValueError):
                pass
        return result


def native_start(root: Path, directory: Path) -> int:
    """Serialize the ordinary native launcher with offline handoff execution."""
    with lifecycle_lock(directory):
        require_no_pending(directory)
        return subprocess.run(
            ["bash", str(root / "scripts/btc-stack.sh"), "start"],
            cwd=root, env={**os.environ, "BTC_INTERNAL_NATIVE_START": "1", "BTC_STACK_BACKEND": "termux"},
            check=False,
        ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture", "status", "start-offline", "native-start"))
    parser.add_argument("--research-lock", type=Path)
    parser.add_argument("--accept-free-btc", type=Decimal)
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    directory = ROOT / "state" / "maintenance"
    try:
        if args.command == "native-start":
            return native_start(ROOT, directory)
        if args.command == "capture":
            with lifecycle_lock(directory):
                require_no_pending(directory)
                result = capture(ROOT, directory)
        elif args.command == "status":
            result = {"status": "OBSERVED", "blockers": []}
            try:
                refs = load_capture(directory)
                result["blockers"] = offline_blockers(ROOT, refs) + visible_conflicts(ROOT)
            except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
                result["blockers"] = ["CAPTURE_UNAVAILABLE_OR_INVALID"]
            try:
                require_no_pending(directory)
                result["pending"] = False
            except (OSError, ValueError, RuntimeError):
                result["pending"] = True
            try:
                receipt = read_private_json(directory, RECEIPT)
                state = receipt.get("status")
                result["last_transaction"] = state if state in (
                    "STARTING", "FAILED_REVIEW_REQUIRED", "STARTED_IN_DRAIN",
                ) else "UNVERIFIED"
            except FileNotFoundError:
                pass
        else:
            if args.confirm != CONFIRM:
                raise Blocked("EXPLICIT_OFFLINE_CONFIRMATION_REQUIRED")
            if args.accept_free_btc is not None and (
                not args.accept_free_btc.is_finite() or args.accept_free_btc < 0
            ):
                raise Blocked("INVALID_FREE_BTC_ACCEPTANCE")
            result = execute(ROOT, directory, args.research_lock, args.accept_free_btc)
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, NotImplementedError) as exc:
        result = {"status": "BLOCKED", "blockers": [str(exc) if isinstance(exc, Blocked) else "UNAVAILABLE"]}
    result.update(stop_authorized=False, restart_authorized=False)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in {"CAPTURED", "STARTED_IN_DRAIN"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
