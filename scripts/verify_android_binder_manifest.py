"""Check aapt XML tree for the narrowly scoped v7 synthetic Binder service."""
import re
import sys
from pathlib import Path

SERVICE = "org.aitrading.gateway.prototype.SyntheticBinderService"
PRIVATE = "org.aitrading.gateway.prototype.TermuxDiagnosticService"


def verify(module: str, tree: str) -> None:
    if module not in {"app", "probe"}:
        raise ValueError("Unknown module")
    if re.search(r"A: android:sharedUserId|E: (receiver|provider|activity-alias)(?: |$)", tree, re.M):
        raise ValueError("Unexpected component or shared UID")
    lines = tree.splitlines()
    components = [
        (index, match.group(1), len(line) - len(line.lstrip()))
        for index, line in enumerate(lines)
        if (match := re.match(r"\s*E: (activity|service)(?: |$)", line))
    ]
    expected = ["activity", "service", "service"] if module == "app" else ["activity"]
    if sorted(kind for _, kind, _ in components) != expected:
        raise ValueError("Unexpected component count")
    remaining = {SERVICE: "0xffffffff", PRIVATE: "0x0"} if module == "app" else {}
    for index, kind, indent in components:
        if kind != "service":
            continue
        block = []
        for line in lines[index + 1:]:
            if len(line) - len(line.lstrip()) <= indent:
                break
            block.append(line.strip())
        attributes = [line for line in block if line.startswith("A: ")]
        names = [name for name in remaining if any(
            re.match(r'A: android:name(?:\([^)]*\))?="' + re.escape(name) + r'"(?: |$)', x)
            for x in attributes
        )]
        if len(names) != 1:
            raise ValueError("Wrong or duplicate Binder service")
        count = 3 if names[0] == PRIVATE else 2
        if len(block) != count or len(attributes) != count:
            raise ValueError("Unexpected service attributes or children")
        if names[0] == PRIVATE and not any(
            re.match(r'A: android:process(?:\([^)]*\))?="'
                     r'(?:org\.aitrading\.gateway\.prototype)?:private_diagnostic"(?: |$)', x)
            for x in attributes
        ):
            raise ValueError("Wrong private process")
        flag = remaining.pop(names[0])
        if not any(re.match(r'A: android:exported(?:\([^)]*\))?=\(type 0x12\)' + flag + r'(?: |$)', x)
                   for x in attributes):
            raise ValueError("Wrong explicit exported flag")
    if remaining:
        raise ValueError("Missing Binder service")


if __name__ == "__main__":
    verify(sys.argv[1], Path(sys.argv[2]).read_text())
