"""Fail closed on APK/source mismatch and emit checksum-bound CI provenance."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

PACKAGE = "org.aitrading.gateway.prototype"
PROBE_PACKAGE = "org.aitrading.gateway.securityprobe"
MARKERS = (b"Synthetic protocol:", b"Cross-UID open probe:", b"Deployment: BLOCKED",
           b"Tampered ciphertext:", b"Keystore key export:")
NAMESPACE_MARKERS = (b"Owner canary:", b"Owner path:", b"Owner aliases:", b"Negative control:",
                     b"Alternate probe:", b"Peer roots:", b"Mount namespace:", b"Cross-UID Keystore:")

CHALLENGE_MARKERS = (b"Owner alias round trip:", b"Same alias round trip:", b"Peer exclusive alias:",
                     b"Source SHA-256:", b"Received SHA-256:", b"AUTH_TAG_REJECTED",
                     b"DECRYPTED_UNEXPECTED", b"INVALID_TOKEN", b"BTC-KS5")

TRANSPORT_MARKERS = (b"Local transport:", b"BTC-LS6:", b"UID_DENIED", b"MAC_DENIED",
                     b"REPLAY_DENIED", b"OPERATION_DENIED", b"EXPIRED_OR_LIMIT")

BINDER_GATEWAY_MARKERS = (b"Binder IPC:", b"BTC-BI7", b"UID_CERT_APPROVED", b"Unix socket: RETIRED",
                          b"org.aitrading.gateway.synthetic.BinderV7")
BINDER_PROBE_MARKERS = (b"Native Binder client:", b"Termux integration: UNVERIFIED",
                        b"BTC-BI7", b"org.aitrading.gateway.synthetic.BinderV7")


def verify(apk: Path, badging: str, source: str, commit: str, kind: str = "gateway") -> dict:
    if kind not in ("gateway", "probe"):
        raise ValueError("Unverified APK role")
    package = PACKAGE if kind == "gateway" else PROBE_PACKAGE
    code = re.findall(r"(?m)^\s*versionCode\s*=\s*(\d+)\s*$", source)
    name = re.findall(r'(?m)^\s*versionName\s*=\s*"([0-9.]+-prototype)"\s*$', source)
    if len(code) != 1 or len(name) != 1 or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Unverified build source")
    packages = [line for line in badging.splitlines() if line.startswith("package:")]
    if len(packages) != 1:
        raise ValueError("Unverified APK package")
    fields = dict(re.findall(r"(\w+)='([^']*)'", packages[0]))
    if (fields.get("name"), fields.get("versionCode"), fields.get("versionName")) != (
        package, code[0], name[0]
    ):
        raise ValueError("APK package/version does not match source")
    with ZipFile(apk) as archive:
        dex = [archive.read(n) for n in archive.namelist() if re.fullmatch(r"classes\d*\.dex", n)]
    if kind == "probe":
        if int(code[0]) < 5:
            raise ValueError("Unsupported probe version")
        markers = CHALLENGE_MARKERS + (b"Deployment: BLOCKED", b"Cross-UID Keystore: UNVERIFIED")
        if int(code[0]) >= 7:
            markers += BINDER_PROBE_MARKERS
    else:
        markers = MARKERS + NAMESPACE_MARKERS if int(code[0]) >= 4 else MARKERS
        if int(code[0]) >= 5:
            markers += CHALLENGE_MARKERS
        if int(code[0]) == 6:
            markers += TRANSPORT_MARKERS
        if int(code[0]) >= 7:
            markers += BINDER_GATEWAY_MARKERS
    if not dex or not all(any(marker in item for item in dex) for marker in markers):
        raise ValueError("Missing APK security report markers")
    return {
        "package": package, "role": kind, "version_code": int(code[0]), "version_name": name[0],
        "checkout_sha": commit, "apk_sha256": hashlib.sha256(apk.read_bytes()).hexdigest(),
        "synthetic_only": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--badging", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--kind", choices=("gateway", "probe"), default="gateway")
    args = parser.parse_args()
    result = verify(args.apk, args.badging.read_text(), args.source.read_text(), args.commit, args.kind)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
