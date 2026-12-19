"""Operator-run synthetic storage probe; no credential access or trading."""
import errno
import json
import os
import stat
from pathlib import Path

TERMUX_HOME = Path("/data/data/com.termux/files/home")
MARKER = TERMUX_HOME / ".btc-gateway-isolation-canary"
GATEWAY = Path("/data/data/org.aitrading.gateway.prototype/no_backup/synthetic-canary.bin")
PAYLOAD = b"BTC-GATEWAY-SYNTHETIC-ONLY\n"


def probe_open(path: Path) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        return "DENIED" if exc.errno in (errno.EACCES, errno.EPERM) else "UNVERIFIED"
    os.close(fd)
    return "OPENED_UNEXPECTED"


def local_marker(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as stream:
            stream.write(PAYLOAD)
            stream.flush()
            os.fsync(stream.fileno())
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_nlink == 1
            and stream.read(len(PAYLOAD) + 1) == PAYLOAD
        )


def main() -> int:
    report = {"uid": os.getuid(), "local_marker_verified": False,
              "gateway_open_probe": "UNVERIFIED", "deployment_authorized": False,
              "independent_uid_verified": False}
    try:
        if Path.home().resolve() == TERMUX_HOME.resolve() and os.getuid() >= 10000:
            report["local_marker_verified"] = local_marker(MARKER)
            if report["local_marker_verified"]:
                report["gateway_open_probe"] = probe_open(GATEWAY)
    except OSError:
        pass
    print(json.dumps(report, sort_keys=True))
    return 0 if report["gateway_open_probe"] == "DENIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
