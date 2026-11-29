"""Gate registration, fixed horizon, paired statistics and fail-closed regression tests."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.research.candidate_v2_research import CandidateV2Research
from app.research.portfolio_forward import code_pin
from app.research.portfolio_oos_ledger import ACCOUNTS, HOUR_MS, MAX_HOURS, SCHEMA, connect, initialize
from app.research.portfolio_promotion_gate import (
    REGISTRATION_NAME,
    confidence,
    evaluate,
    register,
    snapshot,
)
from scripts.run_phase578_portfolio_gate import milestone_keys

START = 1_800_000_000_000


def at(hour: int) -> datetime:
    return datetime.fromtimestamp((START + hour * HOUR_MS) / 1000, tz=UTC)


def pin() -> dict:
    policy = {"name": "confirmed"}
    return {
        "schema_version": SCHEMA, "first_eligible_ms": START, "frozen_at": at(-1).isoformat(),
        "policy": policy, "policy_hash": CandidateV2Research._hash(policy),
        "source": "binance_public_spot_btcusdt_h1", "research_only": True,
        "promotion_allowed": False, "max_hours": MAX_HOURS, "code_pin": code_pin(),
        "portfolio": {"initial_capital": 10000.0},
    }


def registration(start: int = 0) -> dict:
    return {
        "evaluation_start_ms": START + start * HOUR_MS,
        "evaluation_end_exclusive_ms": START + MAX_HOURS * HOUR_MS,
        "registration_hash": "synthetic",
    }


def synthetic(hours: int, *, trading: bool = True) -> list[dict]:
    cash = dict.fromkeys(ACCOUNTS, 10000.0)
    rows = []
    for i in range(hours):
        row = {"hour_ms": START + i * HOUR_MS, "accounts": {}}
        for name in ACCOUNTS:
            trades = []
            candidate = name.startswith("candidate_v2")
            if trading and i % 24 == 1:
                day = i // 24
                gain = (14 if name.endswith("_stress") else 20) if candidate else 5
                pnl = (-4 if candidate else -2) if day % 5 == 0 else gain
                cash[name] += pnl
                sid = "triple_ema" if day % 2 == 0 else "triple_ema_short"
                regime = "BULL_TREND" if day % 2 == 0 else "BEAR_TREND"
                if candidate:
                    sid = f"candidate_v2_{sid}_confirmed"
                trades.append({
                    "order_id": f"phase575-{sid}-{row['hour_ms']}", "strategy_id": sid,
                    "status": "CLOSED", "decision_at": at(i - 1).isoformat(),
                    "opened_at_ms": row["hour_ms"], "closed_at": at(i).isoformat(),
                    "symbol": "BTC/USDT", "research_execution_only": True,
                    "quantity": 0.001, "net_realized_pnl": pnl, "entry_market_regime": regime,
                })
            row["accounts"][name] = {
                "equity_usdt": cash[name], "realized_cash_usdt": cash[name],
                "max_sampled_drawdown": 0.02 if candidate else 0.04,
                "halted": False, "open_positions": 0, "trades": trades,
            }
        rows.append(row)
    return rows


def test_registration_is_exclusive_and_future_only(tmp_path: Path) -> None:
    ledger = tmp_path / "phase577_portfolio_oos.sqlite3"
    initialize(ledger, pin())
    before = ledger.read_bytes()
    assert snapshot(ledger)["state"] == "NOT_REGISTERED"
    reg = register(ledger, now=at(10))
    assert reg["evaluation_start_ms"] == START + 11 * HOUR_MS
    assert reg["evaluation_end_exclusive_ms"] == START + MAX_HOURS * HOUR_MS
    with pytest.raises(FileExistsError):
        register(ledger, now=at(11))
    assert ledger.read_bytes() == before
    with closing(connect(ledger)) as db, db:
        db.execute("INSERT INTO heartbeat VALUES (1, ?, ?)", (at(10).isoformat(), "SUCCESS"))
    result = snapshot(ledger, now=at(10))
    assert result["state"] == "BLOCKED"
    assert result["reason"] == "EVIDENCE_NOT_ADVANCING"
    path = ledger.with_name(REGISTRATION_NAME)
    raw = json.loads(path.read_text())
    raw["contract"]["minimum_sharpe"] = 0
    path.write_text(json.dumps(raw))
    assert snapshot(ledger, now=at(10))["reason"] == "INTEGRITY_OR_REGISTRATION_INVALID"


def test_waiting_at_adequate_sample_and_no_early_acceptance() -> None:
    result = evaluate(synthetic(3000), pin(), registration())
    assert result["metrics"]["candidate_v2"]["closed_trades"] >= 100
    assert result["gates"]["sample_size"] == "PASS"
    assert result["state"] == "WAITING"
    assert result["confidence"]["evaluated"] is False
    assert result["shadow_review_eligible"] is False
    assert "trades_100" in milestone_keys(result)


def test_fixed_endpoint_can_pass_but_never_authorizes_orders() -> None:
    result = evaluate(synthetic(MAX_HOURS), pin(), registration())
    assert result["state"] == "ELIGIBLE_FOR_SHADOW_REVIEW"
    assert all(x == "PASS" for x in result["gates"].values())
    assert result["shadow_review_eligible"] is True
    assert result["promotion_allowed"] is False
    assert result["trade_execution"] is False


def test_fixed_endpoint_rejects_insufficient_sample() -> None:
    result = evaluate(synthetic(MAX_HOURS, trading=False), pin(), registration())
    assert result["state"] == "REJECTED"
    assert result["failed_gates"] == ["sample_size"]
    assert result["metrics"]["candidate_v2"]["profit_factor"] is None


def test_pre_registration_trades_excluded_and_equity_not_reset() -> None:
    result = evaluate(synthetic(100), pin(), registration(48))
    metrics = result["metrics"]["candidate_v2"]
    assert metrics["closed_trades"] == 3
    assert metrics["window_start_equity_usdt"] == 10016
    assert result["observed_hours"] == 52


def test_invalid_cash_and_duplicate_trade_fail_closed() -> None:
    rows = synthetic(4)
    rows[1]["accounts"]["candidate_v2"]["realized_cash_usdt"] += 1
    with pytest.raises(ValueError, match="reconcile"):
        evaluate(rows, pin(), registration())
    rows = synthetic(4)
    trade = rows[1]["accounts"]["candidate_v2"]["trades"][0]
    rows[1]["accounts"]["candidate_v2"]["trades"].append(trade)
    with pytest.raises(ValueError, match="duplicate"):
        evaluate(rows, pin(), registration())


def test_paired_statistics_does_not_claim_superiority_for_equal_returns() -> None:
    values = (0.002, -0.001, 0.003) * 30
    report = confidence(values, values)
    assert report["evaluated"]
    assert report["paired_excess_mean_log_return_lower_bound"] == 0
    assert confidence(values[:20], values[:20]) == {"evaluated": False}


def test_late_registration_refused(tmp_path: Path) -> None:
    ledger = tmp_path / "phase577_portfolio_oos.sqlite3"
    initialize(ledger, pin())
    with pytest.raises(ValueError, match="insufficient remaining"):
        register(ledger, now=at(3000))
    assert not ledger.with_name(REGISTRATION_NAME).exists()
