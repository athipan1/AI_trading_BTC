from decimal import Decimal

import pytest

from app.auto_trading.protective_exit_lifecycle import Stage, new_legs, review


def test_identity_stable_and_scoped() -> None:
    legs = new_legs("account", "entry", 1)
    assert legs == new_legs("account", "entry", 1)
    assert legs != new_legs("other", "entry", 1)
    assert legs != new_legs("account", "entry", 2)
    assert legs[0].client_id != legs[1].client_id


def test_timeout_never_retries() -> None:
    sl, _ = new_legs("account", "entry", 1)
    sl = sl.begin().ambiguous()
    with pytest.raises(ValueError):
        sl.begin()
    sl = sl.observe(client_id=sl.client_id, exchange_id="123", terminal=False, filled=Decimal("0"))
    assert sl.stage == Stage.ACTIVE


def test_wrong_identity_rejected() -> None:
    sl, _ = new_legs("account", "entry", 1)
    with pytest.raises(ValueError):
        sl.begin().observe(client_id="wrong", exchange_id="123", terminal=True, filled=Decimal("0"))


def test_sibling_cleanup_and_reconciliation() -> None:
    sl, tp = new_legs("account", "entry", 1)
    qty = Decimal("0.0012")
    sl = sl.begin().observe(client_id=sl.client_id, exchange_id="1", terminal=True, filled=qty)
    tp = tp.begin().observe(client_id=tp.client_id, exchange_id="2", terminal=False, filled=Decimal("0"))
    result = review(sl, tp, original_quantity=qty, remaining_quantity=Decimal("0"), fills_verified=True)
    assert result["sibling_cleanup_required"]
    assert result["stage"] == "REVIEW_REQUIRED"
    tp = tp.observe(client_id=tp.client_id, exchange_id="2", terminal=True, filled=Decimal("0"))
    result = review(sl, tp, original_quantity=qty, remaining_quantity=Decimal("0"), fills_verified=True)
    assert result["stage"] == "SIMULATED_RECONCILED"
    assert not result["exclusive_ownership_verified"]
    assert not result["restart_authorized"]
    assert not result["cancel_authorized"]
    assert not result["submit_authorized"]


def test_fill_regression_rejected() -> None:
    sl, _ = new_legs("account", "entry", 1)
    sl = sl.begin().observe(client_id=sl.client_id, exchange_id="1", terminal=False, filled=Decimal("0.1"))
    with pytest.raises(ValueError):
        sl.observe(client_id=sl.client_id, exchange_id="1", terminal=True, filled=Decimal("0"))


def test_unverified_fills_block_reconciliation() -> None:
    sl, tp = new_legs("account", "entry", 1)
    sl = sl.begin().observe(client_id=sl.client_id, exchange_id="1", terminal=True, filled=Decimal("1"))
    tp = tp.begin().observe(client_id=tp.client_id, exchange_id="2", terminal=True, filled=Decimal("0"))
    result = review(
        sl, tp, original_quantity=Decimal("1"), remaining_quantity=Decimal("0"), fills_verified=False,
    )
    assert result["stage"] == "REVIEW_REQUIRED"
