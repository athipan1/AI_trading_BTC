from pathlib import Path
from unittest.mock import Mock

import pytest

from app.auto_trading import futures_isolation as isolation
from app.auto_trading.maintenance import MaintenanceGate


def environment() -> dict[str, str]:
    return {
        prefix + suffix: f"value-{i}-{suffix}"
        for i, prefix in enumerate(isolation.PREFIXES)
        for suffix in ("_API_KEY", "_API_SECRET")
    }


def test_distinct() -> None:
    assert set(isolation.credentials(environment()).values()) == {"DISTINCT_CONFIGURED"}


def test_shared_key() -> None:
    env = environment()
    env["BINANCE_FUTURES_OBSERVER_API_KEY"] = env["BINANCE_FUTURES_TESTNET_API_KEY"]
    assert isolation.credentials(env)["futures_observer"] == "SHARED_COMPONENT"


def test_missing() -> None:
    assert set(isolation.credentials({}).values()) == {"UNVERIFIED"}


def test_launch_inhibition(tmp_path: Path) -> None:
    directory = tmp_path / "gate"
    assert not isolation.launch_allowed(directory)
    MaintenanceGate(directory).enable()
    assert isolation.launch_allowed(directory)
    (directory / isolation.RECORD).write_text("invalid")
    assert not isolation.launch_allowed(directory)


def test_probe_blocks_shared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = Mock()
    monkeypatch.setattr(isolation, "BinanceFuturesTestnetBroker", broker)
    result = isolation.inspect(tmp_path, {}, probe=True)
    broker.assert_not_called()
    assert not result["observer_read_api_verified"]


def test_probe_never_authorizes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(isolation, "BinanceFuturesTestnetBroker", Mock())
    monkeypatch.setattr(isolation, "account_exposure", Mock(return_value=(0, 0, 0)))
    result = isolation.inspect(tmp_path, environment(), probe=True)
    assert result["observer_flat_observed"]
    for field in ("observer_read_only_verified", "account_identity_verified",
                  "external_fence_verified", "stop_authorized", "restart_authorized"):
        assert result[field] is False
