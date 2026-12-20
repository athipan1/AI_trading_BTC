from dataclasses import replace

import pytest

from scripts.termux_ipc_transport_gate import SyntheticPeer, evaluate_fixture

PEER = SyntheticPeer(10400, "com.termux", "a" * 64)


@pytest.mark.parametrize(
    "observed",
    [
        None,
        replace(PEER, uid=2000),
        replace(PEER, uid=10454),
        replace(PEER, package="org.aitrading.gateway.securityprobe"),
        replace(PEER, certificate="b" * 64),
    ],
)
def test_wrong_identity_denied(observed):
    assert evaluate_fixture(PEER, observed)["fixture_identity"] == "DENIED"


@pytest.mark.parametrize("verified", [False, True, "true"])
def test_matching_fixture_never_authorizes(verified):
    result = evaluate_fixture(PEER, PEER, transport_verified=verified)
    assert result["fixture_identity"] == "MATCH"
    assert result["binder_identity"] == "UNVERIFIED"
    assert result["termux_integration"] == "UNVERIFIED"
    assert result["deployment"] == "BLOCKED"
    assert result["synthetic_only"] is True
    assert result["fixture_transport"] == (
        "MATCH" if verified is True else "UNVERIFIED"
    )


def test_invalid_pin_denied():
    peer = replace(PEER, certificate="not-a-digest")
    assert evaluate_fixture(peer, peer)["fixture_identity"] == "DENIED"
