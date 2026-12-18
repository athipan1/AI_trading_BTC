from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from app.auto_trading.engine import TestnetAutoTrader
from app.auto_trading.maintenance import GATE_DIR, MaintenanceGate
from app.auto_trading.runtime_adoption import publish_adoption
from app.auto_trading.state_store import AutoTradeStateStore, AutoTradingHalted
from app.auto_trading.writer_lease import singleton, writer_lease
from app.execution.binance_spot_protection import BinanceSpotProtectiveExitService
from app.execution.binance_spot_protection_guard import BinanceSpotProtectionGuard
from app.execution.binance_spot_reconciliation import BinanceSpotProtectionReconciler
from app.execution.binance_testnet_hybrid import BinanceSpotTestnetHybridBroker
from app.integrations.hermes3d.journal import Hermes3DEventJournal
from app.monitoring.binance_fill_reconciler import BinanceSpotFillSource, PositionFillReconciler
from app.monitoring.position_store import PositionStore
from app.monitoring.trade_path_observer import TradePathObserver
from app.notifications.discord_webhook import select_notifier
from app.notifications.line_messaging import LineMessagingNotifier
from app.risk.engine import RiskEngine
from app.strategies.baseline import BaselineStrategy
from app.strategies.triple_ema_breakout import TripleEMAAlignmentBreakoutStrategy

CONFIRMATION_TOKEN = "BINANCE_TESTNET_AUTO"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automatic long-only BTC trading on Binance Spot Testnet"
    )
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--entry-notional-usdt", type=float, default=None)
    parser.add_argument("--candle-limit", type=int, default=None)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=None)
    parser.add_argument("--confirm", default="")
    parser.add_argument("--position-store", default="state/binance-testnet-positions.json")
    parser.add_argument("--state-store", default="state/binance-testnet-auto.json")
    parser.add_argument(
        "--event-journal",
        default=os.environ.get("HERMES3D_EVENT_JOURNAL", "state/hermes3d-events.jsonl"),
    )
    return parser.parse_args()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _line_notifier(require_line: bool) -> LineMessagingNotifier | None:
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    target_id = os.environ.get("LINE_TARGET_ID", "").strip()
    if token and target_id:
        return LineMessagingNotifier(token, target_id)
    if token or target_id:
        raise ValueError("LINE_CHANNEL_ACCESS_TOKEN and LINE_TARGET_ID must both be configured")
    if require_line:
        raise ValueError("automatic trading requires LINE credentials by default")
    return None


def _strategy_state_path(base_path: str, strategy_id: str) -> str:
    path = Path(base_path)
    suffix = path.suffix or ".json"
    return str(path.with_name(f"{path.stem}-{strategy_id}{suffix}"))


def build_traders(args: argparse.Namespace) -> list[TestnetAutoTrader]:
    api_key = os.environ.get("BINANCE_TESTNET_API_KEY", "")
    api_secret = os.environ.get("BINANCE_TESTNET_API_SECRET", "")
    max_notional = float(os.environ.get("BINANCE_TESTNET_MAX_NOTIONAL_USDT", "25"))
    max_exit_notional = float(os.environ.get("BINANCE_TESTNET_MAX_EXIT_NOTIONAL_USDT", "100"))
    default_entry_notional = args.entry_notional_usdt
    if default_entry_notional is None:
        default_entry_notional = float(
            os.environ.get("BTC_TESTNET_AUTO_ENTRY_NOTIONAL_USDT", "10")
        )
    baseline_notional = float(
        os.environ.get("BTC_TESTNET_BASELINE_ENTRY_NOTIONAL_USDT", str(default_entry_notional))
    )
    triple_notional = float(
        os.environ.get("BTC_TESTNET_TRIPLE_EMA_ENTRY_NOTIONAL_USDT", str(default_entry_notional))
    )

    candle_limit = args.candle_limit
    if candle_limit is None:
        candle_limit = int(os.environ.get("BTC_TESTNET_AUTO_CANDLE_LIMIT", "240"))
    if candle_limit < TripleEMAAlignmentBreakoutStrategy.min_candles:
        raise ValueError(
            f"candle_limit must be >= {TripleEMAAlignmentBreakoutStrategy.min_candles} "
            "for Triple EMA strategy"
        )

    broker = BinanceSpotTestnetHybridBroker(
        api_key=api_key,
        api_secret=api_secret,
        max_order_notional_usdt=max_notional,
        max_exit_notional_usdt=max_exit_notional,
    )
    require_line = _env_bool("BTC_TESTNET_AUTO_REQUIRE_LINE", True)
    notifier = select_notifier(lambda: _line_notifier(require_line))
    risk_engine = RiskEngine(
        risk_per_trade_pct=float(os.environ.get("RISK_PER_TRADE_PCT", "0.005")),
        max_position_notional_pct=float(
            os.environ.get("MAX_POSITION_NOTIONAL_PCT", "0.25")
        ),
        min_reward_risk=float(os.environ.get("MIN_REWARD_RISK", "1.5")),
    )
    position_store = PositionStore(args.position_store)
    protection_guard = None
    if _env_bool("BTC_TESTNET_SPOT_PROTECTION_ENABLED", False):
        protection_service = BinanceSpotProtectiveExitService(broker)
        protection_guard = BinanceSpotProtectionGuard(
            protection_service,
            BinanceSpotProtectionReconciler(protection_service, position_store),
        )

    baseline = TestnetAutoTrader(
        broker=broker,
        strategy=BaselineStrategy(),
        risk_engine=risk_engine,
        position_store=position_store,
        state_store=AutoTradeStateStore(_strategy_state_path(args.state_store, "baseline")),
        notifier=notifier,
        maintenance_gate=MaintenanceGate(GATE_DIR),
        symbol=args.symbol,
        timeframe=args.timeframe,
        entry_notional_usdt=baseline_notional,
        candle_limit=candle_limit,
        protection_guard=protection_guard,
    )
    triple = TestnetAutoTrader(
        broker=broker,
        strategy=TripleEMAAlignmentBreakoutStrategy(),
        risk_engine=risk_engine,
        position_store=position_store,
        state_store=AutoTradeStateStore(_strategy_state_path(args.state_store, "triple-ema")),
        notifier=notifier,
        maintenance_gate=MaintenanceGate(GATE_DIR),
        symbol=args.symbol,
        timeframe=args.timeframe,
        entry_notional_usdt=triple_notional,
        candle_limit=candle_limit,
    )
    return [baseline, triple]


def market_execution_blockers(traders: list[TestnetAutoTrader]) -> dict[str, str]:
    """Read every shared-Spot strategy state before permitting any strategy execution."""
    blockers = {}
    for trader in traders:
        try:
            state = trader.state_store.load()
            attempt = state.get("order_attempt")
            if state.get("halted") is not False:
                blockers[trader.strategy_id] = "HALTED_OR_UNVERIFIED"
            elif attempt is not None and (
                not isinstance(attempt, dict) or attempt.get("status") != "FINALIZED"
            ):
                blockers[trader.strategy_id] = "ATTEMPT_UNRESOLVED"
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError):
            blockers[trader.strategy_id] = "STATE_UNVERIFIED"
    return blockers


def run_strategy_cycle(
    traders: list[TestnetAutoTrader],
    trade_path: TradePathObserver,
    event_journal: Hermes3DEventJournal,
    *,
    watch: bool,
    latched: bool,
) -> str:
    """Contain a strategy fault without admitting another writer on shared inventory."""
    for trader in traders:
        blockers = market_execution_blockers(traders)
        if latched or blockers:
            for candidate in traders:
                print(json.dumps({
                    "event": "SPOT_MARKET_BLOCKED",
                    "strategy_id": candidate.strategy_id,
                    "blockers": blockers,
                    "latched": latched,
                }, sort_keys=True))
            if not watch:
                raise SystemExit(2)
            return "MARKET_HALTED"
        try:
            result = trader.run_once()
            trade_path.capture_result(result)
            event_journal.publish_result(result)
            print(json.dumps(result, sort_keys=True))
        except AutoTradingHalted as exc:
            event_journal.publish_circuit_breaker(strategy_id=trader.strategy_id, reason=str(exc))
            print(json.dumps({
                "event": "AUTO_TRADING_HALTED",
                "strategy_id": trader.strategy_id,
                "reason": str(exc),
            }, sort_keys=True))
            if not watch:
                raise SystemExit(2) from exc
            return "MARKET_HALTED"
        except Exception as exc:
            print(json.dumps({
                "event": "CHECK_ERROR",
                "strategy_id": trader.strategy_id,
                "error": f"{exc.__class__.__name__}: {exc}",
            }, sort_keys=True))
            if not watch:
                raise
            return "CHECK_ERROR"
    return "OK"


def main() -> None:
    args = parse_args()
    if args.confirm != CONFIRMATION_TOKEN:
        raise SystemExit(f"automatic trading requires --confirm {CONFIRMATION_TOKEN}")

    interval_seconds = args.interval_seconds
    if interval_seconds is None:
        interval_seconds = int(os.environ.get("BTC_TESTNET_AUTO_INTERVAL_SECONDS", "30"))
    if interval_seconds < 10:
        raise SystemExit("automatic trading interval must be at least 10 seconds")

    _run(args, interval_seconds)


@singleton("spot-auto")
def _run(args: argparse.Namespace, interval_seconds: int) -> None:
    traders = build_traders(args)
    event_journal = Hermes3DEventJournal(args.event_journal)
    primary = traders[0]
    trade_path = TradePathObserver(primary.position_store)
    reconciler = PositionFillReconciler(
        position_store=primary.position_store,
        fill_source=BinanceSpotFillSource(primary.broker),
    )
    preflight = primary.broker.preflight(primary.symbol)
    print(json.dumps({"event": "PREFLIGHT_OK", "preflight": preflight}, sort_keys=True))
    if primary.notifier is not None:
        try:
            primary.notifier.send_text(
                "\n".join(
                    [
                        "Trading BTC",
                        "🤖 Binance Spot Testnet Auto Trading เริ่มตรวจสอบสถานะ (DRAIN/HALT อาจระงับงาน)",
                        f"คู่: {primary.symbol}",
                        f"Timeframe: {primary.timeframe}",
                        "Market data: Binance Public Spot (read-only)",
                        "Execution: Binance Spot Testnet",
                        "Strategies: BASELINE + TRIPLE_EMA",
                        f"Baseline entry cap: {traders[0].entry_notional_usdt:.2f} USDT",
                        f"Triple EMA entry cap: {traders[1].entry_notional_usdt:.2f} USDT",
                        "Max position: 1 position ต่อ strategy",
                    ]
                )
            )
        except Exception as exc:
            print(
                json.dumps(
                    {
                        "event": "NOTIFICATION_WARNING",
                        "notification": "startup",
                        "error": f"{exc.__class__.__name__}: {exc}",
                    },
                    sort_keys=True,
                )
            )

    default_scope = (
        args.watch and args.symbol == "BTC/USDT" and args.timeframe == "1h"
        and args.state_store == "state/binance-testnet-auto.json"
        and args.position_store == "state/binance-testnet-positions.json"
    )
    market_latched = False
    while True:
        with writer_lease("spot") as acquired:
            if acquired:
                if default_scope and primary.maintenance_gate is not None:
                    publish_adoption("spot-auto", primary.maintenance_gate)
                cycle = run_strategy_cycle(
                    traders, trade_path, event_journal, watch=args.watch, latched=market_latched,
                )
                market_latched = market_latched or cycle == "MARKET_HALTED"

                if cycle == "OK":
                    try:
                        live_price = primary.broker.current_price(primary.symbol)
                        observed = trade_path.observe_open_positions(primary.symbol, float(live_price))
                        print(
                            json.dumps(
                                {
                                    "event": "TRADE_PATH_OBSERVATION",
                                    "source": "spot_live_price",
                                    "price": live_price,
                                    "positions_observed": observed,
                                },
                                sort_keys=True,
                            )
                        )
                    except Exception as exc:
                        print(
                            json.dumps(
                                {
                                    "event": "TRADE_PATH_OBSERVATION_WARNING",
                                    "error": f"{exc.__class__.__name__}: {exc}",
                                },
                                sort_keys=True,
                            )
                        )

                    reconciliation = reconciler.reconcile_all()
                    print(json.dumps({"event": "FILL_RECONCILIATION", **reconciliation}, sort_keys=True))

            else:
                print(json.dumps({"event": "WRITER_BUSY_OR_UNAVAILABLE"}))
                if not args.watch:
                    raise SystemExit(2)
        if not args.watch:
            break
        time.sleep(interval_seconds)


if __name__ == "__main__":
    main()