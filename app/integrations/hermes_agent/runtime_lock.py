"""Private, fixed-name runtime files; no PID-based signaling."""
from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path


def private_fd(path: Path, *, create: bool = True, append: bool = False) -> int:
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT
    if append:
        flags |= os.O_APPEND
    fd = os.open(path, flags, 0o600)
    try:
        meta = os.fstat(fd)
        if (
            not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
            or meta.st_mode & 0o077 or meta.st_nlink != 1
        ):
            raise PermissionError("private runtime file required")
        return fd
    except BaseException:
        os.close(fd)
        raise


def try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def lock_busy(path: Path) -> bool:
    fd = private_fd(path)
    try:
        return not try_lock(fd)
    finally:
        os.close(fd)
