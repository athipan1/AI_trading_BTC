"""PIDFD-only compatibility for native Termux. Never falls back to numeric kill."""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import platform
import signal
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.notifications.cutover import native_python


@dataclass(frozen=True)
class Backend:
    name: str
    open: Callable[[int, int], int]
    send: Callable[[int, int], None]


def native_android() -> bool:
    try:
        return native_python(os.fsencode(Path("/proc/self/exe").readlink()))
    except OSError:
        return False


def checked(result: int) -> int:
    if result < 0:
        code = ctypes.get_errno() or errno.EIO
        raise OSError(code, os.strerror(code))
    return int(result)


def libc_backend() -> Backend:
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        open_fn, send_fn = libc.pidfd_open, libc.pidfd_send_signal
    except AttributeError:
        # Linux arm64 uses asm-generic syscall numbers. Do not guess another ABI.
        if platform.machine() != "aarch64" or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise NotImplementedError("PIDFD_ABI_UNSUPPORTED") from None
        syscall = libc.syscall
        syscall.restype = ctypes.c_long
        syscall.argtypes = [ctypes.c_long]

        def open_raw(pid: int, flags: int) -> int:
            return checked(syscall(ctypes.c_long(434), ctypes.c_long(pid), ctypes.c_long(flags)))

        def send_raw(fd: int, sig: int) -> None:
            checked(syscall(
                ctypes.c_long(424), ctypes.c_long(fd), ctypes.c_long(sig),
                ctypes.c_void_p(), ctypes.c_long(0),
            ))

        return Backend("ANDROID_ARM64_SYSCALL", open_raw, send_raw)
    open_fn.argtypes = [ctypes.c_int, ctypes.c_uint]
    open_fn.restype = ctypes.c_int
    send_fn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    send_fn.restype = ctypes.c_int

    def open_libc(pid: int, flags: int) -> int:
        return checked(open_fn(pid, flags))

    def send_libc(fd: int, sig: int) -> None:
        checked(send_fn(fd, sig, None, 0))

    return Backend("ANDROID_LIBC", open_libc, send_libc)


def backend() -> Backend:
    open_fn = getattr(os, "pidfd_open", None)
    send_fn = getattr(signal, "pidfd_send_signal", None)
    if callable(open_fn) and callable(send_fn):
        return Backend("PYTHON", open_fn, send_fn)
    if not native_android():
        raise NotImplementedError("PIDFD_UNAVAILABLE")
    return libc_backend()


def self_test() -> dict[str, Any]:
    """Signal zero targets only this test process, never a live scheduler."""
    current = backend()
    fd = current.open(os.getpid(), 0)
    try:
        current.send(fd, 0)
    finally:
        os.close(fd)
    return {"status": "PASS", "backend": current.name}


def probe() -> dict[str, Any]:
    """Run in a child: Android seccomp may reject a syscall by terminating it."""
    result: dict[str, Any] = {
        "status": "UNVERIFIED",
        "python_open": callable(getattr(os, "pidfd_open", None)),
        "python_send": callable(getattr(signal, "pidfd_send_signal", None)),
    }
    try:
        child = subprocess.run(
            [sys.executable, "-m", "app.auto_trading.pidfd", "--self-test"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if child.returncode != 0:
            result["child_returncode"] = child.returncode
            return result
        data = json.loads(child.stdout)
        if isinstance(data, dict) and data.get("status") == "PASS" and data.get("backend") in (
            "PYTHON", "ANDROID_LIBC", "ANDROID_ARM64_SYSCALL",
        ):
            result.update(status="PASS", backend=data["backend"])
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        pass
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        result = self_test() if args.self_test else probe()
    except (OSError, ValueError, NotImplementedError, AttributeError) as exc:
        result = {"status": "UNVERIFIED", "error_type": type(exc).__name__}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
