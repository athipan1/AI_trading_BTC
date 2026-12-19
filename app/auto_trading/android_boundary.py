"""Read-only Android capability discovery, never isolation attestation."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.auto_trading.pidfd import native_android

SYSTEM = Path("/system/bin")


@dataclass(frozen=True)
class Observation:
    status: str
    value: str | None = None


def observe(*args: str) -> Observation:
    """Fixed internal commands; never return raw error messages."""
    allowed = {
        ("getprop", "ro.build.version.sdk"), ("getprop", "ro.product.cpu.abi"),
        ("getenforce",), ("pm", "list", "features"),
    }
    if args not in allowed:
        return Observation("UNSUPPORTED")
    env = {"PATH": "/system/bin", "LANG": "C"}
    if args[0] == "pm":
        # Fixed Android runtime paths, not inherited shell variables.
        env.update(ANDROID_ROOT="/system", ANDROID_DATA="/data")
    try:
        result = subprocess.run(
            [str(SYSTEM / args[0]), *args[1:]], capture_output=True,
            text=True, timeout=5, check=False, env=env,
        )
        if len(result.stdout) > 65536 or len(result.stderr) > 65536:
            return Observation("INVALID_OUTPUT")
        if result.returncode:
            diagnostic = (result.stderr + result.stdout).lower()
            if "permission denied" in diagnostic or "securityexception" in diagnostic:
                return Observation("PERMISSION_DENIED")
            return Observation("COMMAND_FAILED")
        return Observation("OBSERVED", result.stdout.strip())
    except PermissionError:
        return Observation("PERMISSION_DENIED")
    except FileNotFoundError:
        return Observation("COMMAND_UNAVAILABLE")
    except subprocess.TimeoutExpired:
        return Observation("TIMEOUT")
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return Observation("UNVERIFIED")


def query(*args: str) -> str | None:
    """Compatibility wrapper for existing callers."""
    return observe(*args).value


def process_domain() -> str | None:
    try:
        with Path("/proc/self/attr/current").open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            return None
        match = re.fullmatch(rb"u:r:([a-zA-Z0-9_]+):s[0-9]+(?::[c0-9,]+)?", raw.strip(b"\x00\n"))
        return match.group(1).decode("ascii") if match else None
    except OSError:
        return None


def sdk_level(raw: str | None) -> int | None:
    if raw is None or not re.fullmatch(r"[0-9]{1,3}", raw):
        return None
    value = int(raw)
    return value if value > 0 else None


def feature(raw: str | None, name: str) -> str:
    if raw is None or not any(line.startswith("feature:") for line in raw.splitlines()):
        return "UNVERIFIED"
    return "ADVERTISED" if f"feature:{name}" in raw.splitlines() else "NOT_ADVERTISED"


def audit() -> dict[str, Any]:
    native = native_android()
    uid = os.getuid()
    euid = os.geteuid()
    sdk = sdk_level(query("getprop", "ro.build.version.sdk")) if native else None
    selinux_probe = observe("getenforce") if native else Observation("NOT_APPLICABLE")
    feature_probe = observe("pm", "list", "features") if native else Observation("NOT_APPLICABLE")
    selinux = selinux_probe.value
    features = feature_probe.value
    domain = process_domain() if native else None
    abi = query("getprop", "ro.product.cpu.abi") if native else None
    if abi not in {"arm64-v8a", "armeabi-v7a", "x86", "x86_64"}:
        abi = None
    eligible = native and uid == euid and uid >= 10000 and sdk is not None and sdk >= 23
    prototype = eligible and abi is not None and selinux not in {"Permissive", "Disabled"}
    eligible = eligible and selinux == "Enforcing" and abi is not None
    return {
        "schema_version": 1,
        "stage": "CAPABILITY_OBSERVED" if eligible else "CAPABILITY_UNVERIFIED",
        "reason": "INDEPENDENT_APP_AND_DEVICE_TESTS_REQUIRED",
        "native_android": native, "uid": uid, "effective_uid": euid,
        "sdk": sdk, "abi": abi,
        "architecture": platform.machine(),
        "selinux": selinux if selinux in {"Enforcing", "Permissive", "Disabled"} else "UNVERIFIED",
        "managed_users": feature(features, "android.software.managed_users"),
        "device_admin": feature(features, "android.software.device_admin"),
        "build_tools_on_path": {
            name: shutil.which(name) is not None for name in ("java", "javac", "gradle", "adb")
        },
        "companion_candidate": eligible,
        "prototype_compatible": prototype,
        "selinux_probe": selinux_probe.status,
        "feature_probe": feature_probe.status,
        "selinux_domain": domain,
        "work_profile_verified": False, "independent_uid_verified": False,
        "credential_containment_verified": False, "external_fence_verified": False,
        "full_hermes_authorized": False, "deployment_authorized": False,
        "restart_authorized": False, "stop_authorized": False,
        "submit_authorized": False, "handoff_authorized": False,
        "order_sent": False, "signal_sent": False,
    }


def main() -> int:
    result = audit()
    print(json.dumps(result, sort_keys=True))
    return 0 if result["companion_candidate"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
