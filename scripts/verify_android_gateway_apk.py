"""Fail closed on APK/source mismatch and emit checksum-bound CI provenance."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

PACKAGE = "org.aitrading.gateway.prototype"
MARKERS = (b"Synthetic protocol:", b"Cross-UID open probe:", b"Deployment: BLOCKED",
           b"Tampered ciphertext:", b"Keystore key export:")
NAMESPACE_MARKERS = (b"Owner canary:", b"Owner path:", b"Owner aliases:", b"Negative control:",
                     b"Alternate probe:", b"Peer roots:", b"Mount namespace:", b"Cross-UID Keystore:")


def verify(apk: Path, badging: str, source: str, commit: str) -> dict:
    code = re.findall(r"(?m)^\s*versionCode\s*=\s*(\d+)\s*$", source)
    name = re.findall(r'(?m)^\s*versionName\s*=\s*"([0-9.]+-prototype)"\s*$', source)
    if len(code) != 1 or len(name) != 1 or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Unverified build source")
    packages = [line for line in badging.splitlines() if line.startswith("package:")]
    if len(packages) != 1:
        raise ValueError("Unverified APK package")
    fields = dict(re.findall(r"(\w+)='([^']*)'", packages[0]))
    if (fields.get("name"), fields.get("versionCode"), fields.get("versionName")) != (
        PACKAGE, code[0], name[0]
    ):
        raise ValueError("APK package/version does not match source")
    with ZipFile(apk) as archive:
        dex = [archive.read(n) for n in archive.namelist() if re.fullmatch(r"classes\d*\.dex", n)]
    markers = MARKERS + NAMESPACE_MARKERS if int(code[0]) >= 4 else MARKERS
    if not dex or not all(any(marker in item for item in dex) for marker in markers):
        raise ValueError("Missing APK security report markers")
    return {
        "package": PACKAGE, "version_code": int(code[0]), "version_name": name[0],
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
    args = parser.parse_args()
    result = verify(args.apk, args.badging.read_text(), args.source.read_text(), args.commit)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
