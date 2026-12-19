"""Read-only Android capability discovery, never isolation attestation."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.auto_trading.pidfd import native_android

SYSTEM = Path("/system/bin")


def query(*args: str) -> str | None:
    """Only internal fixed commands; discard errors and never echo raw diagnostics."""
    try:
        result = subprocess.run(
            [str(SYSTEM / args[0]), *args[1:]], capture_output=True,
            text=True, timeout=5, check=False,
            env={"PATH": "/system/bin", "LANG": "C"},
        )
        if result.returncode or len(result.stdout) > 65536:
            return None
        return result.stdout.strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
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
    selinux = query("getenforce") if native else None
    features = query("pm", "list", "features") if native else None
    abi = query("getprop", "ro.product.cpu.abi") if native else None
    if abi not in {"arm64-v8a", "armeabi-v7a", "x86", "x86_64"}:
        abi = None
    eligible = native and uid == euid and uid >= 10000 and sdk is not None and sdk >= 23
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
