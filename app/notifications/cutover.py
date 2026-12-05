"""Native-host notification cutover checks; no trading or configuration writes."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path

from app.integrations.hermes_agent.restricted_config import ID
from app.notifications.discord_webhook import (
    MODE_ENV,
    WEBHOOK_ENV,
    NotificationDeliveryError,
    notification_mode,
    select_notifier,
)
from app.notifications.hermes_discord import ALERT_CHANNEL_ENV

LEGACY_KEYS = ("LINE_CHANNEL_ACCESS_TOKEN", "LINE_TARGET_ID", WEBHOOK_ENV)
PRODUCERS = {
    "spot-auto": "scripts/run_binance_testnet_auto.py",
    "futures-short": "scripts/run_binance_futures_testnet_short.py",
    "spot-monitor": "scripts/monitor_binance_testnet_positions.py",
    "phase562-scheduler": "scripts/run_phase562_termux_scheduler.py",
}
MAX_READ = 1024 * 1024


def check_environment(
    env: Mapping[str, str], channel_id: str, *, retired: bool = False,
) -> list[str]:
    """Return fixed error codes only; never expose an environment value."""
    issues: list[str] = []
    if not ID.fullmatch(channel_id):
        issues.append("invalid_expected_channel")
    try:
        if notification_mode(env) != "HERMES_DISCORD":
            issues.append("wrong_notification_mode")
    except ValueError:
        issues.append("invalid_notification_mode")
    if env.get(ALERT_CHANNEL_ENV, "").strip() != channel_id:
        issues.append("alert_channel_mismatch")
    if retired and any(env.get(key, "").strip() for key in LEGACY_KEYS):
        issues.append("legacy_credentials_present")
    return issues


def bounded_read(path: Path, limit: int = MAX_READ) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("oversized input")
    return data


def process_environment(data: bytes) -> dict[str, str]:
    """Read only selected variables from a Linux initial process environment."""
    selected = {MODE_ENV, ALERT_CHANNEL_ENV, *LEGACY_KEYS}
    values: dict[str, str] = {}
    for item in data.split(b"\0"):
        key, sep, value = item.partition(b"=")
        if not sep:
            continue
        name = key.decode("utf-8", errors="replace")
        if name in selected:
            if name in values:
                raise ValueError("duplicate notification variable")
            values[name] = value.decode("utf-8")
    return values


def process_start(stat: bytes) -> bytes:
    # comm may contain spaces and parentheses; field 22 is starttime.
    end = stat.rfind(b")")
    fields = stat[end + 1:].split()
    if end < 0 or len(fields) < 20 or fields[0] in {b"Z", b"X"}:
        raise ValueError("invalid process")
    if not fields[19].isdigit():
        raise ValueError("invalid process start")
    return fields[19]


_ANDROID_LINKERS = frozenset({
    b"/system/bin/linker",
    b"/system/bin/linker64",
    b"/apex/com.android.runtime/bin/linker",
    b"/apex/com.android.runtime/bin/linker64",
})
_PYTHON = re.compile(rb"python(?:3(?:\.[0-9]+)?)?\Z")


_TERMUX_BIN = b"/data/data/com.termux/files/usr/bin/"


def native_python(path: bytes) -> bool:
    return os.path.dirname(path) + b"/" == _TERMUX_BIN and bool(_PYTHON.fullmatch(os.path.basename(path)))


def matches_process(
    args: list[bytes], root: Path, script: str, *, executable: bytes | None = None,
) -> bool:
    """Recognize exact script invocation forms, including observed Termux exec rewriting."""
    if not args:
        return False
    rewritten = (
        len(args) >= 3 and args[0] == b"python" and args[1] == _TERMUX_BIN + b"python"
    )
    if rewritten and (executable is None or not native_python(executable)):
        return False
    offset = 1 if rewritten or args[0] in _ANDROID_LINKERS else 0
    if len(args) <= offset + 1:
        return False
    interpreter = args[offset]
    if not _PYTHON.fullmatch(os.path.basename(interpreter)):
        return False
    if offset and not native_python(interpreter):
        return False
    return args[offset + 1] in {os.fsencode(script), os.fsencode(root / script)}


def check_process(
    root: Path, proc: Path, name: str, script: str, channel_id: str, *, retired: bool,
) -> list[str]:
    """Check the named PID, script, checkout and initial environment, or fail closed."""
    try:
        pid = bounded_read(root / "runtime" / "pids" / f"{name}.pid", 32).strip()
        if not pid.isdigit() or not 1 <= int(pid) <= 2**31 - 1:
            return ["invalid_pid"]
        directory = proc / str(int(pid))
        before = process_start(bounded_read(directory / "stat", 4096))
        args = bounded_read(directory / "cmdline").split(b"\0")
        executable = None
        if len(args) >= 3 and args[0] == b"python" and args[1] == _TERMUX_BIN + b"python":
            executable = os.fsencode((directory / "exe").readlink())
        if not matches_process(args, root, script, executable=executable):
            return ["unexpected_process"]
        if (directory / "cwd").resolve(strict=True) != root:
            return ["unexpected_checkout"]
        env = process_environment(bounded_read(directory / "environ"))
        if before != process_start(bounded_read(directory / "stat", 4096)):
            return ["process_changed"]
        if pid != bounded_read(root / "runtime" / "pids" / f"{name}.pid", 32).strip():
            return ["process_changed"]
        return check_environment(env, channel_id, retired=retired)
    except (OSError, ValueError, RuntimeError):
        return ["process_unverified"]


def no_line() -> None:
    raise ValueError("LINE is not permitted in the cutover test")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel-id", required=True, help="Expected private alert channel")
    parser.add_argument("--runtime", action="store_true", help="Check four native stack PID files")
    parser.add_argument("--retired", action="store_true", help="Require legacy credentials absent")
    parser.add_argument("--send-test", action="store_true", help="Send one non-sensitive test via router")
    args = parser.parse_args()
    if not ID.fullmatch(args.channel_id):
        parser.error("invalid expected channel ID")
    checks = {"current_environment": check_environment(
        os.environ, args.channel_id, retired=args.retired,
    )}
    if args.runtime:
        root = Path(__file__).resolve().parents[2]
        for name, script in PRODUCERS.items():
            checks[name] = check_process(
                root, Path("/proc"), name, script, args.channel_id, retired=args.retired,
            )
    result = {"checks": checks, "configuration_ok": not any(checks.values())}
    delivery = "not_requested"
    if args.send_test:
        delivery = "blocked"
        if result["configuration_ok"]:
            logging.getLogger("httpx").setLevel(logging.CRITICAL)
            logging.getLogger("httpcore").setLevel(logging.CRITICAL)
            try:
                notifier = select_notifier(no_line)
                if notifier is None:
                    delivery = "unconfirmed"
                else:
                    ack = notifier.send_text("[TEST] AI Trading BTC | Phase 5.9.0.5.8 | cutover")
                    delivery = "confirmed" if ack.get("sent") is True else "unconfirmed"
            except (NotificationDeliveryError, ValueError, OSError):
                delivery = "unconfirmed"
    result["synthetic_delivery"] = delivery
    print(json.dumps(result, sort_keys=True))
    return 0 if result["configuration_ok"] and delivery in {"confirmed", "not_requested"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
