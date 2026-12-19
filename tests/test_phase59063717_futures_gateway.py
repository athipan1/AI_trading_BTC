from unittest.mock import Mock, patch

import pytest

from app.auto_trading.futures_gateway import dispatch, observer_broker


@pytest.mark.parametrize("raw", [
    b'{"operation":"submit"}', b'{"operation":"cancel"}',
    b'{"operation":"exposure","path":"/fapi/v1/order"}',
    b'{"operation":"submit","operation":"exposure"}', b"x" * 257,
])
def test_denied_without_transport(raw: bytes) -> None:
    broker = Mock()
    with patch("app.auto_trading.futures_gateway.account_exposure") as exposure:
        assert dispatch(raw, broker)["stage"] == "BLOCKED"
        exposure.assert_not_called()
    assert not broker.mock_calls


def test_exposure_only() -> None:
    with patch("app.auto_trading.futures_gateway.account_exposure", return_value=(1, 2, 3)):
        result = dispatch(b'{"operation":"exposure"}', Mock())
    assert result["positions"] == 1
    assert result["algo_orders"] == 3
    assert result["submit_authorized"] is False
    assert result["credential_containment_verified"] is False


def test_error_redacted() -> None:
    with patch("app.auto_trading.futures_gateway.account_exposure", side_effect=RuntimeError("secret")):
        result = dispatch(b'{"operation":"exposure"}', Mock())
    assert result["reason"] == "READ_FAILED"
    assert "secret" not in str(result)


def test_mixed_environment_denied() -> None:
    with pytest.raises(ValueError):
        observer_broker({
            "BINANCE_FUTURES_OBSERVER_API_KEY": "a",
            "BINANCE_FUTURES_OBSERVER_API_SECRET": "b",
            "BINANCE_FUTURES_TESTNET_API_KEY": "c",
        })


def test_missing_credentials_denied() -> None:
    with pytest.raises(ValueError):
        observer_broker({})
