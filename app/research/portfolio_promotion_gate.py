"""Phase 5.7.8: fixed-horizon, read-only candidate portfolio review gate.

Never imports an execution client or modifies a Phase 5.7.7 pinned file.
Registration is a separate write-once contract, not a new portfolio freeze.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sqlite3
import statistics
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.research.candidate_v2_research import CandidateV2Research
from app.research.portfolio_forward import code_pin, first_eligible
from app.research.portfolio_oos_ledger import (
    ACCOUNTS,
    HOUR_MS,
    MAX_HOURS,
    connect,
    digest,
    read_pin,
    read_rows,
)

SCHEMA = "phase578_portfolio_gate_v1"
CONTRACT = {
    "minimum_hours": 90 * 24,
    "minimum_closed_trades_each_base": 100,
    "minimum_candidate_stress_trades": 100,
    "minimum_candidate_entries_each_trend_regime": 10,
    "minimum_profit_factor": 1.3,
    "minimum_sharpe": 1.0,
    "maximum_sampled_drawdown": 0.10,
    "daily_block_length": 7,
    "bootstrap_replicates": 2000,
    "bootstrap_seed": 578,
    "one_sided_lower_quantile": 0.025,
    "decision_rule": "FIXED_ORIGINAL_PHASE577_HORIZON_NO_EARLY_ACCEPTANCE",
}
REGISTRATION_NAME = "phase578_gate_registration.json"


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid numeric evidence")
    return float(value)


def _timestamp(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("naive evidence timestamp")
    return int(parsed.timestamp() * 1000)


def _source_hash() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _validate_experiment(pin: dict[str, Any]) -> None:
    if (
        pin["research_only"] is not True or pin["promotion_allowed"] is not False
        or pin["source"] != "binance_public_spot_btcusdt_h1"
        or pin["max_hours"] != MAX_HOURS
        or pin["first_eligible_ms"] != first_eligible(datetime.fromisoformat(pin["frozen_at"]))
        or CandidateV2Research._hash(pin["policy"]) != pin["policy_hash"]
        or pin["code_pin"]["sources"] != code_pin()["sources"]
        or _number(pin["portfolio"]["initial_capital"]) <= 0
    ):
        raise ValueError("foreign or changed frozen portfolio experiment")


def register(
    ledger: Path, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Register once against the original experiment; never reset the OOS clock."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        raise ValueError("registration requires a timezone-aware clock")
    target = ledger.with_name(REGISTRATION_NAME)
    with closing(connect(ledger, readonly=True)) as db:
        db.execute("BEGIN")
        pin = read_pin(db)
        _validate_experiment(pin)
        rows = read_rows(db, pin)
    if current < datetime.fromisoformat(pin["frozen_at"]):
        raise ValueError("registration predates original freeze")
    start = max(pin["first_eligible_ms"], first_eligible(current))
    if rows and rows[-1]["hour_ms"] >= start:
        raise ValueError("clock behind existing evidence")
    end = pin["first_eligible_ms"] + MAX_HOURS * HOUR_MS
    if end - start < CONTRACT["minimum_hours"] * HOUR_MS:
        raise ValueError("insufficient remaining frozen horizon; do not reset or refreeze")
    body = {
        "schema_version": SCHEMA, "experiment_hash": digest(pin),
        "registered_at": current.astimezone(UTC).isoformat(),
        "evaluation_start_ms": start, "evaluation_end_exclusive_ms": end,
        "contract": CONTRACT, "evaluator_sha256": _source_hash(),
    }
    payload = {**body, "registration_hash": digest(body)}
    encoded = json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())
    return payload


def _read_registration(path: Path, pin: dict[str, Any], now: datetime) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError("registration symlink forbidden")
    raw = json.loads(path.read_text(encoding="utf-8"))
    body = {key: value for key, value in raw.items() if key != "registration_hash"}
    registered = datetime.fromisoformat(raw["registered_at"])
    if (
        raw["schema_version"] != SCHEMA or raw["registration_hash"] != digest(body)
        or raw["experiment_hash"] != digest(pin) or raw["contract"] != CONTRACT
        or raw["evaluator_sha256"] != _source_hash()
        or registered.tzinfo is None or registered > now
        or registered < datetime.fromisoformat(pin["frozen_at"])
        or raw["evaluation_start_ms"] != max(pin["first_eligible_ms"], first_eligible(registered))
        or raw["evaluation_end_exclusive_ms"] != pin["first_eligible_ms"] + MAX_HOURS * HOUR_MS
        or raw["evaluation_end_exclusive_ms"] - raw["evaluation_start_ms"] < 90 * 24 * HOUR_MS
    ):
        raise ValueError("registration or evaluator changed; no re-registration")
    return raw


def _validate_accounts(rows: list[dict[str, Any]], pin: dict[str, Any]) -> None:
    cash = dict.fromkeys(ACCOUNTS, _number(pin["portfolio"]["initial_capital"]))
    seen: dict[str, set[str]] = {name: set() for name in ACCOUNTS}
    latched = dict.fromkeys(ACCOUNTS, False)
    start = pin["first_eligible_ms"]
    for row in rows:
        hour = row["hour_ms"]
        for name, account in row["accounts"].items():
            _number(account["equity_usdt"])
            if _number(account["max_sampled_drawdown"]) < 0:
                raise ValueError("negative drawdown")
            if type(account["halted"]) is not bool or (latched[name] and not account["halted"]):
                raise ValueError("invalid circuit breaker history")
            latched[name] = account["halted"]
            positions = account["open_positions"]
            if type(positions) is not int or not 0 <= positions <= 2:
                raise ValueError("invalid open position count")
            for trade in account["trades"]:
                decision = _timestamp(trade["decision_at"])
                opened = trade["opened_at_ms"]
                closed = _timestamp(trade["closed_at"])
                sid = trade["strategy_id"]
                allowed = {"triple_ema", "triple_ema_short"}
                if name.startswith("candidate_v2"):
                    allowed = {f"candidate_v2_{s}_{pin['policy']['name']}" for s in allowed}
                oid = trade["order_id"]
                if (
                    sid not in allowed or trade["status"] != "CLOSED"
                    or oid != f"phase575-{sid}-{opened}" or oid in seen[name]
                    or decision < start or decision % HOUR_MS or opened != decision + HOUR_MS
                    or not opened <= closed == hour or trade["symbol"] != "BTC/USDT"
                    or trade["research_execution_only"] is not True
                    or _number(trade["quantity"]) <= 0
                ):
                    raise ValueError("foreign, duplicate or non-prospective closed trade")
                seen[name].add(oid)
                cash[name] += _number(trade["net_realized_pnl"])
            if not math.isclose(
                cash[name], _number(account["realized_cash_usdt"]), rel_tol=1e-9, abs_tol=1e-7,
            ):
                raise ValueError("closed PnL does not reconcile to realized cash")


def _daily_returns(equity: list[float]) -> list[float]:
    # Exactly 24 successive H1 observations per day, aligned to registration.
    # No overlapping days; incomplete final day omitted from statistics only.
    daily = [equity[index] for index in range(0, len(equity), 24)]
    if any(value <= 0 for value in daily):
        return []
    return [b / a - 1 for a, b in zip(daily, daily[1:], strict=False)]


def _metrics(
    name: str, rows: list[dict[str, Any]], selected: list[dict[str, Any]],
    pin: dict[str, Any], start: int,
) -> tuple[dict[str, Any], list[float]]:
    previous = [row for row in rows if row["hour_ms"] < start]
    initial = (
        _number(previous[-1]["accounts"][name]["equity_usdt"])
        if previous else _number(pin["portfolio"]["initial_capital"])
    )
    equity = [initial] + [_number(row["accounts"][name]["equity_usdt"]) for row in selected]
    trades = [
        trade for row in selected for trade in row["accounts"][name]["trades"]
        if _timestamp(trade["decision_at"]) >= start
    ]
    pnl = [_number(t["net_realized_pnl"]) for t in trades]
    positive = sum(x for x in pnl if x > 0)
    negative = -sum(x for x in pnl if x < 0)
    daily = _daily_returns(equity)
    sharpe = sortino = None
    if len(daily) >= 2:
        avg = statistics.mean(daily)
        sd = statistics.stdev(daily)
        downside = math.sqrt(statistics.mean([min(x, 0.0) ** 2 for x in daily]))
        if sd > 0:
            sharpe = avg / sd * math.sqrt(365)
        if downside > 0:
            sortino = avg / downside * math.sqrt(365)
    regimes = Counter(t.get("entry_market_regime", "UNKNOWN") for t in trades)
    return {
        "closed_trades": len(trades), "window_start_equity_usdt": initial,
        "window_end_equity_usdt": equity[-1],
        "return_fraction": equity[-1] / initial - 1 if initial > 0 else None,
        "net_closed_pnl_usdt": sum(pnl),
        "expectancy_usdt": statistics.mean(pnl) if pnl else None,
        "profit_factor": positive / negative if negative > 0 else None,
        "profit_factor_unbounded": positive > 0 and negative == 0,
        "sharpe_daily_annualized": sharpe, "sortino_daily_annualized": sortino,
        "daily_observations": len(daily),
        "max_sampled_drawdown": max(
            (_number(row["accounts"][name]["max_sampled_drawdown"]) for row in rows), default=0.0,
        ),
        "circuit_breaker_latched": any(row["accounts"][name]["halted"] for row in rows),
        "nonpositive_equity": any(row["accounts"][name]["equity_usdt"] <= 0 for row in rows),
        "entry_regime_counts": dict(regimes),
    }, daily


@lru_cache(maxsize=4)
def confidence(candidate: tuple[float, ...], control: tuple[float, ...]) -> dict[str, Any]:
    """Paired circular 7-day moving-block bootstrap of daily log returns."""
    if len(candidate) != len(control) or len(candidate) < 90 or any(
        x <= -1 for x in candidate + control
    ):
        return {"evaluated": False}
    c = [math.log1p(x) for x in candidate]
    delta = [a - math.log1p(b) for a, b in zip(c, control, strict=True)]
    n = len(c)
    rng = random.Random(CONTRACT["bootstrap_seed"])
    absolute: list[float] = []
    relative: list[float] = []
    for _ in range(CONTRACT["bootstrap_replicates"]):
        indices = []
        while len(indices) < n:
            offset = rng.randrange(n)
            indices.extend((offset + j) % n for j in range(CONTRACT["daily_block_length"]))
        sample = indices[:n]
        absolute.append(sum(c[i] for i in sample) / n)
        relative.append(sum(delta[i] for i in sample) / n)
    rank = int(CONTRACT["one_sided_lower_quantile"] * (len(absolute) - 1))
    return {
        "evaluated": True, "method": "PAIRED_CIRCULAR_7_DAY_BLOCK_BOOTSTRAP",
        "daily_observations": n, "replicates": len(absolute),
        "candidate_mean_log_return_lower_bound": sorted(absolute)[rank],
        "paired_excess_mean_log_return_lower_bound": sorted(relative)[rank],
    }


def _base(state: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA, "phase": "5.7.8", "state": state,
        "research_only": True, "trade_execution": False, "promotion_allowed": False,
        "shadow_review_eligible": False, "contract": CONTRACT,
        "reason": reason,
    }


def evaluate(
    rows: list[dict[str, Any]], pin: dict[str, Any], registration: dict[str, Any],
) -> dict[str, Any]:
    """Pure evaluation over a previously verified ledger and gate registration."""
    _validate_accounts(rows, pin)
    start, end = registration["evaluation_start_ms"], registration["evaluation_end_exclusive_ms"]
    selected = [row for row in rows if start <= row["hour_ms"] < end]
    metrics: dict[str, Any] = {}
    daily: dict[str, list[float]] = {}
    for name in ACCOUNTS:
        metrics[name], daily[name] = _metrics(name, rows, selected, pin, start)
    c, b, stress = (metrics[name] for name in ("candidate_v2", "canonical", "candidate_v2_stress"))
    complete = bool(rows and rows[-1]["hour_ms"] + HOUR_MS == end)
    sample = (
        len(selected) >= CONTRACT["minimum_hours"]
        and min(c["closed_trades"], b["closed_trades"]) >= CONTRACT["minimum_closed_trades_each_base"]
        and stress["closed_trades"] >= CONTRACT["minimum_candidate_stress_trades"]
    )
    gates = {
        "evidence_integrity": "PASS",
        "fixed_horizon": "PASS" if complete else "WAITING",
        "sample_size": "PASS" if sample else "FAIL" if complete else "WAITING",
    }
    statistical: dict[str, Any] = {"evaluated": False}
    criteria = {
        "net_profitability": False, "profit_factor": False, "sharpe": False,
        "portfolio_risk": False, "cost_stress": False, "relative_return": False,
        "entry_regime_coverage": False, "statistical_confidence": False,
    }
    if complete and sample:
        statistical = confidence(tuple(daily["candidate_v2"]), tuple(daily["canonical"]))
        criteria = {
            "net_profitability": (
                c["return_fraction"] is not None and c["return_fraction"] > 0
                and c["expectancy_usdt"] is not None and c["expectancy_usdt"] > 0
            ),
            "profit_factor": c["profit_factor_unbounded"] or (
                c["profit_factor"] is not None and c["profit_factor"] >= CONTRACT["minimum_profit_factor"]
            ),
            "sharpe": c["sharpe_daily_annualized"] is not None
                and c["sharpe_daily_annualized"] >= CONTRACT["minimum_sharpe"],
            "portfolio_risk": all(
                not item["circuit_breaker_latched"] and not item["nonpositive_equity"]
                and item["max_sampled_drawdown"] <= CONTRACT["maximum_sampled_drawdown"]
                for item in (c, stress)
            ) and c["max_sampled_drawdown"] <= b["max_sampled_drawdown"],
            "cost_stress": (
                stress["return_fraction"] is not None and stress["return_fraction"] > 0
                and stress["expectancy_usdt"] is not None and stress["expectancy_usdt"] > 0
                and metrics["canonical_stress"]["return_fraction"] is not None
                and stress["return_fraction"] >= metrics["canonical_stress"]["return_fraction"]
            ),
            "relative_return": c["return_fraction"] is not None and b["return_fraction"] is not None
                and c["return_fraction"] > b["return_fraction"],
            "entry_regime_coverage": all(
                c["entry_regime_counts"].get(regime, 0)
                >= CONTRACT["minimum_candidate_entries_each_trend_regime"]
                for regime in ("BULL_TREND", "BEAR_TREND")
            ),
            "statistical_confidence": statistical.get("evaluated") is True
                and statistical["candidate_mean_log_return_lower_bound"] > 0
                and statistical["paired_excess_mean_log_return_lower_bound"] > 0,
        }
    for name, passed in criteria.items():
        gates[name] = ("PASS" if passed else "FAIL") if complete and sample else "WAITING"
    eligible = complete and all(value == "PASS" for value in gates.values())
    state = "ELIGIBLE_FOR_SHADOW_REVIEW" if eligible else "REJECTED" if complete else "WAITING"
    return {
        **_base(state), "shadow_review_eligible": eligible,
        "experiment_hash": digest(pin), "registration_hash": registration["registration_hash"],
        "evaluation_start_ms": start, "evaluation_end_exclusive_ms": end,
        "observed_hours": len(selected), "required_hours": (end - start) // HOUR_MS,
        "gates": gates, "metrics": metrics, "confidence": statistical,
        "failed_gates": [name for name, value in gates.items() if value == "FAIL"],
        "limits": [
            "No early acceptance; one fixed evaluation at original 5000-hour endpoint.",
            "Equity includes carry-in positions; trade metrics exclude pre-registration decisions.",
            "Entry regime coverage is a trade proxy, not full market regime coverage.",
            "Bootstrap is approximate, conditional on this path and chosen block length; not proof of edge.",
            "Synthetic Spot H1 execution and sampled drawdown, not actual Futures fills or liquidation.",
            "Manual review and separate shadow authorization always required.",
        ],
    }


def snapshot(ledger: Path, *, now: datetime | None = None) -> dict[str, Any]:
    current = now or datetime.now(UTC)
    if not ledger.exists():
        return _base("BLOCKED", "LEDGER_MISSING")
    path = ledger.with_name(REGISTRATION_NAME)
    if not path.exists():
        return _base("NOT_REGISTERED", "REGISTER_BEFORE_FUTURE_EVIDENCE")
    try:
        with closing(connect(ledger, readonly=True)) as db:
            db.execute("BEGIN")
            pin = read_pin(db)
            _validate_experiment(pin)
            registration = _read_registration(path, pin, current)
            rows = read_rows(db, pin)
            beat = db.execute("SELECT observed_at, result FROM heartbeat WHERE id=1").fetchone()
        latest = rows[-1]["hour_ms"] + HOUR_MS if rows else None
        now_ms = int(current.timestamp() * 1000)
        if latest is not None and latest > now_ms:
            raise ValueError("future evidence")
        if not beat:
            return _base("BLOCKED", "COLLECTOR_HEARTBEAT_MISSING")
        age = (current - datetime.fromisoformat(beat[0])).total_seconds()
        complete = latest == registration["evaluation_end_exclusive_ms"]
        if beat[1] != "SUCCESS" or age < -120 or (
            complete and _timestamp(beat[0]) < latest
        ) or (not complete and (age > 900 or (latest is not None and now_ms - latest > 2 * HOUR_MS))):
            return _base("BLOCKED", "COLLECTOR_ERROR_OR_STALE")
        if not rows and now_ms > pin["first_eligible_ms"] + 3 * HOUR_MS:
            return _base("BLOCKED", "EVIDENCE_NOT_ADVANCING")
        return evaluate(rows, pin, registration)
    except (
        OSError, sqlite3.Error, ValueError, TypeError, KeyError,
        AttributeError, OverflowError, ZeroDivisionError,
    ):
        return _base("BLOCKED", "INTEGRITY_OR_REGISTRATION_INVALID")
