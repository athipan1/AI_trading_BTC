"""Interactive synthetic-only local transport acceptance client; no trading integration."""
import getpass
import hashlib
import hmac
import os
import re
import secrets
import socket
import struct
import sys
import time
import warnings

PAIR = re.compile(r"BTC-LS6:([0-9a-f]{32}):([1-9][0-9]{0,9}):([1-9][0-9]{0,9}):([0-9a-f]{64})")
REQUEST_SIZE = 57
RESPONSE_SIZE = 33


def parse_pairing(code: str) -> tuple[bytes, int, int, bytes]:
    match = PAIR.fullmatch(code)
    if not match:
        raise ValueError("INVALID_PAIRING")
    sid, gateway, termux, secret = match.groups()
    gateway_uid, termux_uid = int(gateway), int(termux)
    if gateway_uid == termux_uid or max(gateway_uid, termux_uid) >= 2**31:
        raise ValueError("INVALID_UID")
    return bytes.fromhex(sid), gateway_uid, termux_uid, bytes.fromhex(secret)


def tag(key: bytes, sid: bytes, direction: bytes, body: bytes) -> bytes:
    return hmac.digest(key, b"BTC-LS6:" + direction + b":" + sid + body, hashlib.sha256)


def request(key: bytes, sid: bytes, counter: int, nonce: bytes, operation: int = 1) -> bytes:
    if len(nonce) != 16 or not 0 < counter < 2**63:
        raise ValueError("INVALID_REQUEST")
    body = struct.pack(">Q16sB", counter, nonce, operation)
    return body + tag(key, sid, b"request", body)


def verify_response(key: bytes, sid: bytes, frame: bytes, response: bytes) -> bool:
    if len(frame) != REQUEST_SIZE or len(response) != RESPONSE_SIZE or response[0] != 1:
        return False
    return hmac.compare_digest(response[1:], tag(key, sid, b"response", frame[:25] + response[:1]))


def exchange(sid: bytes, gateway_uid: int, frame: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(b"\0btc-ls6-" + sid.hex().encode("ascii"))
        _, uid, _ = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != gateway_uid:
            raise PermissionError("GATEWAY_UID_MISMATCH")
        client.sendall(frame)
        client.shutdown(socket.SHUT_WR)
        # Response is fixed-size; read one extra byte to reject overlong replies.
        result = bytearray()
        deadline = time.monotonic() + 3
        while len(result) <= RESPONSE_SIZE:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("RESPONSE_TIMEOUT")
            client.settimeout(remaining)
            part = client.recv(RESPONSE_SIZE + 1 - len(result))
            if not part:
                return bytes(result)
            result.extend(part)
        raise ValueError("OVERSIZED_RESPONSE")


def run(code: str) -> bool:
    sid, gateway_uid, termux_uid, key = parse_pairing(code)
    if os.getuid() != termux_uid:
        raise PermissionError("TERMUX_UID_MISMATCH")
    first = request(key, sid, 1, secrets.token_bytes(16))
    second = request(key, sid, 2, secrets.token_bytes(16))
    altered = second[:-1] + bytes([second[-1] ^ 1])
    unsupported = request(key, sid, 2, secrets.token_bytes(16), 2)
    final = request(key, sid, 3, secrets.token_bytes(16))
    cases = (
        ("Mutual authentication", first, True),
        ("Replay denial", first, False),
        ("Tampered MAC denial", altered, False),
        ("Unsupported operation denial", unsupported, False),
        ("Fresh authenticated request", final, True),
    )
    for label, frame, expected in cases:
        response = exchange(sid, gateway_uid, frame)
        passed = verify_response(key, sid, frame, response) if expected else response == b""
        print(f"{label}: {'PASS' if passed else 'FAILED'}")
        if not passed:
            return False
    print("Gateway peer UID:", gateway_uid)
    print("Termux UID:", termux_uid)
    print("Compare all five Gateway audit reasons; empty response alone is not proof.")
    return True


def main() -> int:
    print("Synthetic local transport only. Deployment: BLOCKED.")
    if not sys.stdin.isatty():
        print("Interactive terminal required; do not pass pairing code as CLI argument.")
        return 1
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            code = getpass.getpass("Paste temporary BTC-LS6 pairing code (hidden): ")
        ok = run(code)
    except (OSError, ValueError, EOFError, KeyboardInterrupt, AttributeError, getpass.GetPassWarning):
        print("Transport: UNVERIFIED (unavailable, denied, invalid, or interrupted)")
        return 1
    print("Client evidence:", "PASS" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
