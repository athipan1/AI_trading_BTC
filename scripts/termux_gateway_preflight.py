"""Read-only native Termux preflight. Never grants trading or Binder authority."""
import json
import os
import sys


def assess(uid, prefix, executable, android_root):
    native = (
        type(uid) is int and 10000 <= uid % 100000 <= 19999
        and prefix == "/data/data/com.termux/files/usr"
        and executable.startswith(prefix + "/bin/")
        and android_root == "/system"
    )
    return {
        "native_context": "CANDIDATE" if native else "UNVERIFIED",
        "uid": uid,
        "binder_identity": "UNVERIFIED",
        "termux_integration": "UNVERIFIED",
        "deployment": "BLOCKED",
        "synthetic_only": True,
    }

def main():
    result = assess(os.getuid(), os.environ.get("PREFIX", ""),
                    sys.executable, os.environ.get("ANDROID_ROOT", ""))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["native_context"] == "CANDIDATE" else 2

if __name__ == "__main__":
    raise SystemExit(main())
