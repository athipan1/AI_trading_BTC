from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from app.auto_trading.exchange_readiness import observe, save_evidence
from app.auto_trading.maintenance import ATTEMPT_FILES, POSITION_FILES, MaintenanceGate
from app.integrations.hermes3d.runtime_operations import (
    MAINTENANCE_COUNT_KEYS,
    MAINTENANCE_EVIDENCE,
    maintenance_readiness,
    runtime_operations,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SECRET = "PRIVATE_CANARY"


def brokers() -> tuple[Mock, Mock]:
    spot = Mock()
    futures = Mock()
    payloads = {
        "/api/v3/account": {"balances": [{"asset": "BTC", "free": "0", "locked": "0"}], "secret": SECRET},
        "/api/v3/openOrders": [],
        "/api/v3/openOrderList": [],
        "/fapi/v3/positionRisk": [{"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "-0.001"}],
        "/fapi/v1/openOrders": [],
        "/fapi/v1/openAlgoOrders": [{"symbol": "BTCUSDT", "algoId": 42, "secret": SECRET}],
    }

    def request(method: str, path: str, **kwargs: Any) -> Any:
        assert method == "GET"
        assert kwargs["signed"] is True
        return payloads[path]

    spot._request.side_effect = request
    futures._request.side_effect = request
    return spot, futures


def test_observe_uses_signed_get_only_and_reports_algo_orders() -> None:
    spot, futures = brokers()
    result = observe(spot, futures)
    assert result == {
        "spot_btc_inventory": False, "spot_open_orders": 0, "spot_open_lists": 0,
        "futures_positions": 1, "futures_open_orders": 0, "futures_algo_orders": 1,
    }
    assert SECRET not in json.dumps(result)
    assert spot._request.call_count == futures._request.call_count == 3
    assert futures._request.call_args_list[-1].args == ("GET", "/fapi/v1/openAlgoOrders")


def test_missing_and_failed_probes_remain_unknown_not_zero() -> None:
    spot, futures = brokers()
    futures._request.side_effect = RuntimeError(SECRET)
    result = observe(spot, futures)
    assert result["spot_open_orders"] == 0
    assert result["futures_positions"] is result["futures_algo_orders"] is None
    assert SECRET not in json.dumps(result)
    assert all(value is None for value in observe(None, None).values())


@pytest.mark.parametrize("payload", [
    {"code": -1}, [{"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "NaN"}],
    [{"symbol": "OTHER", "positionSide": "BOTH", "positionAmt": "0"}],
])
def test_malformed_futures_position_is_unknown(payload: object) -> None:
    futures = Mock()
    futures._request.return_value = payload
    assert observe(None, futures)["futures_positions"] is None


def clear_local() -> dict[str, Any]:
    return {
        "positions": {
            name: {"unresolved": 0, "closed_reconciliation_unconfirmed": 0}
            for name in POSITION_FILES
        },
        "attempts": {name: {"halted": False, "attempt": "FINALIZED"} for name in ATTEMPT_FILES},
        "local_state_clear": True,
    }


def seed(directory: Path, *, started: datetime = NOW, checked: datetime = NOW) -> dict[str, Any]:
    MaintenanceGate(directory).enable()
    payload = {
        "schema_version": 1, "started_at": started.isoformat(), "checked_at": checked.isoformat(),
        "exchange": {**dict.fromkeys(MAINTENANCE_COUNT_KEYS, 0), "spot_btc_inventory": False},
        "local": clear_local(), "secret": SECRET,
    }
    write_evidence(directory, payload)
    return payload


def write_evidence(directory: Path, payload: dict[str, Any]) -> None:
    path = directory / MAINTENANCE_EVIDENCE
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)


def test_fresh_flat_evidence_is_not_restart_authority(tmp_path: Path) -> None:
    directory = tmp_path / "maintenance"
    seed(directory)
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    result = runtime_operations(tmp_path / "missing", now=NOW, maintenance_dir=directory)["maintenance"]
    assert result["requested_mode"] == "DRAIN"
    assert result["exchange_verified"] is result["local_state_clear"] is True
    assert result["readiness"] == "BLOCKED"
    assert result["restart_authorized"] is result["runtime_adoption_verified"] is False
    assert "OPERATOR_REVIEW_REQUIRED" in result["blockers"]
    assert SECRET not in json.dumps(result)
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("seconds", [121, -1])
def test_expired_or_future_evidence_clears_counts(tmp_path: Path, seconds: int) -> None:
    directory = tmp_path / "maintenance"
    stamp = NOW - timedelta(seconds=seconds)
    seed(directory, started=stamp, checked=stamp)
    result = maintenance_readiness(directory, NOW)
    assert result["freshness"] == "STALE"
    assert result["exchange_verified"] is False
    assert all(value is None for value in result["exchange"].values())
    assert result["restart_authorized"] is False


def test_mismatch_and_missing_fields_block(tmp_path: Path) -> None:
    directory = tmp_path / "maintenance"
    payload = seed(directory)
    payload["exchange"]["futures_positions"] = 1
    payload["exchange"]["futures_algo_orders"] = None
    payload["local"]["attempts"][ATTEMPT_FILES[0]]["attempt"] = SECRET
    write_evidence(directory, payload)
    result = maintenance_readiness(directory, NOW)
    assert not result["exchange_verified"] and not result["local_state_clear"]
    assert "FUTURES_COUNT_MISMATCH" in result["blockers"]
    assert "EXCHANGE_EXPOSURE_OR_ORDERS" in result["blockers"]
    assert SECRET not in json.dumps(result)


def test_private_atomic_evidence_and_no_mode_change(tmp_path: Path) -> None:
    directory = tmp_path / "maintenance"
    gate = MaintenanceGate(directory)
    gate.enable()
    started = datetime.now(UTC)
    save_evidence(directory, {**dict.fromkeys(MAINTENANCE_COUNT_KEYS, 0),
                             "spot_btc_inventory": False}, started, clear_local())
    path = directory / MAINTENANCE_EVIDENCE
    assert path.stat().st_mode & 0o777 == 0o600
    assert gate.status() == "DRAIN"
    assert maintenance_readiness(directory, datetime.now(UTC))["exchange_verified"] is True
    path.chmod(0o644)
    assert maintenance_readiness(directory, datetime.now(UTC))["exchange_verified"] is False


def test_missing_and_symlink_evidence_never_create_files(tmp_path: Path) -> None:
    directory = tmp_path / "maintenance"
    assert maintenance_readiness(directory, NOW)["restart_authorized"] is False
    assert not directory.exists()
    MaintenanceGate(directory).enable()
    canary = tmp_path / "canary"
    canary.write_text(SECRET)
    (directory / MAINTENANCE_EVIDENCE).symlink_to(canary)
    result = maintenance_readiness(directory, NOW)
    assert result["freshness"] == "UNAVAILABLE"
    assert SECRET not in json.dumps(result)
