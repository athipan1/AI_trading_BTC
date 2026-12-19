"""Report fixed synthetic namespace observations without granting authority."""

import errno
import json
import os
import re
import stat
from pathlib import Path

from scripts.android_gateway_canary import MARKER, PAYLOAD, TERMUX_HOME, local_marker

ROOTS = (Path("/data/data"), Path("/data/user/0"))
PEER = "org.aitrading.gateway.prototype"
LOCAL = "com.termux"
CANARY = Path("no_backup/synthetic-canary.bin")
TERMUX_CANARY = Path("files/home/.btc-gateway-isolation-canary")


def error_name(exc: OSError) -> str:
    return errno.errorcode.get(exc.errno, "OTHER")


def open_evidence(path: Path) -> dict:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        os.close(fd)
    except OSError as exc:
        return {
            "result": "DENIED" if exc.errno in (errno.EACCES, errno.EPERM) else "UNVERIFIED",
            "errno": error_name(exc),
        }
    return {"result": "OPENED_UNEXPECTED", "errno": "NONE"}


def stat_evidence(path: Path) -> dict:
    try:
        info = path.stat()
    except OSError as exc:
        return {"errno": error_name(exc)}
    return {"errno": "NONE", "uid": info.st_uid}


def owner_alias(path: Path, local: Path) -> dict:
    try:
        info = path.lstat()
        original = local.lstat()
        valid = (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                 and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                 and (info.st_dev, info.st_ino) == (original.st_dev, original.st_ino))
        return {"verified": valid and local_marker_read_only(path), "uid": info.st_uid,
                "bytes": info.st_size}
    except OSError as exc:
        return {"verified": False, "errno": error_name(exc)}


def local_marker_read_only(path: Path) -> bool:
    # Open only our own fixed synthetic marker, never create an alias file.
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


def namespace_id() -> str:
    try:
        value = os.readlink("/proc/self/ns/mnt")
    except OSError:
        return "UNVERIFIED"
    return value if re.fullmatch(r"mnt:\[\d+\]", value) else "UNVERIFIED"


def selected_mounts(lines) -> list:
    allowed = {str(path) for root in ROOTS for path in (root, root / LOCAL)}
    result = []
    for line in lines:
        left, sep, right = line.partition(" - ")
        fields, fs = left.split(), right.split()
        if sep and len(fields) >= 5 and fs and fields[4] in allowed:
            if re.fullmatch(r"[a-zA-Z0-9_.-]+", fs[0]):
                result.append({"path": fields[4], "fs": fs[0]})
        if len(result) == 16:
            break
    return result


def main() -> int:
    report = {"uid": os.getuid(), "local_marker_verified": False,
              "independent_uid_verified": False, "deployment_authorized": False,
              "cross_uid_keystore": "UNVERIFIED"}
    try:
        if Path.home().resolve() != TERMUX_HOME.resolve() or os.getuid() < 10000:
            print(json.dumps(report, indent=2))
            return 1
        report["local_marker_verified"] = local_marker(MARKER)
        if not report["local_marker_verified"]:
            print(json.dumps(report, indent=2))
            return 1
        report["owner_path"] = str(MARKER)
        report["owner_aliases"] = {str(root): owner_alias(root / LOCAL / TERMUX_CANARY, MARKER)
                                   for root in ROOTS}
        report["negative_control"] = open_evidence(TERMUX_HOME / ".namespace-negative-control-v4")
        report["peer_roots"] = {str(root): stat_evidence(root / PEER) for root in ROOTS}
        report["peer_canary"] = {str(root): open_evidence(root / PEER / CANARY) for root in ROOTS}
        report["mount_namespace"] = namespace_id()
        try:
            with open("/proc/self/mountinfo", encoding="utf-8") as stream:
                report["selected_mounts"] = selected_mounts(stream)
        except OSError:
            report["selected_mounts"] = "UNVERIFIED"
    except OSError as exc:
        report["error"] = error_name(exc)
        print(json.dumps(report, indent=2))
        return 1
    print(json.dumps(report, indent=2))
    # Report collection success is not security acceptance.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
