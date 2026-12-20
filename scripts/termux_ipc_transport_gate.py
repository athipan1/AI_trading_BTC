"""Synthetic design model only; never an IPC endpoint or identity attestation."""

from dataclasses import dataclass


@dataclass(frozen=True)
class SyntheticPeer:
    uid: int
    package: str
    certificate: str


def evaluate_fixture(approved, observed, *, transport_verified=False):
    """Compare test fixtures; even a match cannot grant runtime authority."""
    match = (
        isinstance(approved, SyntheticPeer)
        and isinstance(observed, SyntheticPeer)
        and type(approved.uid) is int
        and 10000 <= approved.uid % 100000 <= 19999
        and approved.package == "com.termux"
        and len(approved.certificate) == 64
        and all(c in "0123456789abcdef" for c in approved.certificate)
        and approved == observed
        and type(observed.uid) is int
    )
    return {
        "fixture_identity": "MATCH" if match else "DENIED",
        "fixture_transport": "MATCH" if transport_verified is True else "UNVERIFIED",
        "binder_identity": "UNVERIFIED",
        "termux_integration": "UNVERIFIED",
        "deployment": "BLOCKED",
        "synthetic_only": True,
    }
