from __future__ import annotations

import argparse
import json
import os
import time

from app.auto_trading.futures_isolation import launch_allowed
from app.auto_trading.futures_short_engine import FuturesShortAutoTrader
from app.auto_trading.maintenance import GATE_DIR, MaintenanceGate
from app.auto_trading.runtime_adoption import publish_adoption
from app.auto_trading.state_store import AutoTradeStateStore, AutoTradingHalted
from app.auto_trading.writer_lease import singleton, writer_lease
from app.execution.binance_futures_testnet import BinanceFuturesTestnetBroker
from app.integrations.hermes3d.journal import Hermes3DEventJournal
from app.monitoring.binance_fill_reconciler import BinanceFuturesFillSource, PositionFillReconciler
from app.monitoring.position_store import PositionStore
from app.monitoring.trade_path_observer import TradePathObserver
from app.notifications.discord_webhook import select_notifier
from app.notifications.line_messaging import LineMessagingNotifier
from app.risk.engine import RiskEngine
from app.strategies.triple_ema_short import TripleEMAShortStrategy

CONFIRMATION_TOKEN = "BINANCE_FUTURES_TESTNET_SHORT"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Automatic Triple EMA SHORT trading on Binance USD-M Futures demo"
    )
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--timeframe", default="1h")
    parser.add_argument("--entry-notional-usdt", type=float, default=None)
    parser.add_argument("--candle-limit", type=int, default=None)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval-seconds", type=int, default=None)
    parser.add_argument("--confirm", default="")
    parser.add_argument(
        "--position-store",
        default="state/binance-futures-testnet-short-positions.json",
    )
    parser.add_argument(
        "--state-store",
        default="state/binance-futures-testnet-short-auto.json",
    )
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
        raise ValueError("Futures SHORT automation requires LINE credentials by default")
    return None


def build_trader(args: argparse.Namespace) -> FuturesShortAutoTrader:
    api_key = os.environ.get("BINANCE_FUTURES_TESTNET_API_KEY", "")
    api_secret = os.environ.get("BINANCE_FUTURES_TESTNET_API_SECRET", "")
    max_notional = float(os.environ.get("BINANCE_FUTURES_TESTNET_MAX_NOTIONAL_USDT", "100"))
    entry_notional = args.entry_notional_usdt
    if entry_notional is None:
        entry_notional = float(os.environ.get("BTC_FUTURES_SHORT_ENTRY_NOTIONAL_USDT", "55"))
    candle_limit = args.candle_limit
    if candle_limit is None:
        candle_limit = int(os.environ.get("BTC_FUTURES_SHORT_CANDLE_LIMIT", "240"))

    broker = BinanceFuturesTestnetBroker(
        api_key=api_key,
        api_secret=api_secret,
        max_order_notional_usdt=max_notional,
    )
    risk_engine = RiskEngine(
        risk_per_trade_pct=float(os.environ.get("RISK_PER_TRADE_PCT", "0.005")),
        max_position_notional_pct=float(
            os.environ.get("MAX_POSITION_NOTIONAL_PCT", "0.25")
        ),
        min_reward_risk=float(os.environ.get("MIN_REWARD_RISK", "1.5")),
    )
    notifier = select_notifier(
        lambda: _line_notifier(_env_bool("BTC_FUTURES_SHORT_REQUIRE_LINE", True))
    )
    return FuturesShortAutoTrader(
        broker=broker,
        strategy=TripleEMAShortStrategy(),
        risk_engine=risk_engine,
        position_store=PositionStore(args.position_store),
        state_store=AutoTradeStateStore(args.state_store),
        notifier=notifier,
        maintenance_gate=MaintenanceGate(GATE_DIR),
        symbol=args.symbol,
        timeframe=args.timeframe,
        entry_notional_usdt=entry_notional,
        candle_limit=candle_limit,
    )


def main() -> None:
    args = parse_args()
    if args.confirm != CONFIRMATION_TOKEN:
        raise SystemExit(f"automatic SHORT trading requires --confirm {CONFIRMATION_TOKEN}")
    interval_seconds = args.interval_seconds
    if interval_seconds is None:
        interval_seconds = int(os.environ.get("BTC_FUTURES_SHORT_INTERVAL_SECONDS", "30"))
    if interval_seconds < 10:
        raise SystemExit("automatic trading interval must be at least 10 seconds")

    _run(args, interval_seconds)


@singleton("futures-short")
def _run(args: argparse.Namespace, interval_seconds: int) -> None:
    if not launch_allowed(GATE_DIR):
        raise SystemExit("Futures launch inhibited: retirement intent or gate unavailable")
    trader = build_trader(args)
    event_journal = Hermes3DEventJournal(args.event_journal)
    trade_path = TradePathObserver(trader.position_store)
    reconciler = PositionFillReconciler(
        position_store=trader.position_store,
        fill_source=BinanceFuturesFillSource(trader.broker),
    )
    preflight = trader.broker.preflight(trader.symbol)
    print(json.dumps({"event": "FUTURES_PREFLIGHT_OK", "preflight": preflight}, sort_keys=True))
    if trader.notifier is not None:
        try:
            trader.notifier.send_text(
                "\n".join(
                    [
                        "Trading BTC",
                        "🔻 Binance Futures Demo Triple EMA SHORT เริ่มทำงาน",
                        f"คู่: {trader.symbol}",
                        f"Timeframe: {trader.timeframe}",
                        "Entry: EMA200 > EMA50 > EMA20 และ Close H1 < EMA20",
                        "Exit: TP 2R / SL EMA50 / Close H1 > EMA50",
                        f"Entry cap: {trader.entry_notional_usdt:.2f} USDT",
                        f"Exchange minimum: {preflight['minimum_entry_notional_usdt']:.2f} USDT",
                        "Max position: 1 SHORT",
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
        and args.state_store == "state/binance-futures-testnet-short-auto.json"
        and args.position_store == "state/binance-futures-testnet-short-positions.json"
    )
    while True:
        with writer_lease("futures") as acquired:
            if acquired:
                if default_scope and trader.maintenance_gate is not None:
                    publish_adoption("futures-short", trader.maintenance_gate)
                try:
                    result = trader.run_once()
                    trade_path.capture_result(result)
                    event_journal.publish_result(result)
                    print(json.dumps(result, sort_keys=True))
                except AutoTradingHalted as exc:
                    event_journal.publish_circuit_breaker(
                        strategy_id=trader.strategy_id,
                        reason=str(exc),
                    )
                    print(
                        json.dumps(
                            {
                                "event": "FUTURES_SHORT_HALTED",
                                "strategy_id": trader.strategy_id,
                                "reason": str(exc),
                                "state": trader.state_store.load(),
                            },
                            sort_keys=True,
                        )
                    )
                    raise SystemExit(2) from exc
                except Exception as exc:
                    print(
                        json.dumps(
                            {
                                "event": "FUTURES_SHORT_CHECK_ERROR",
                                "strategy_id": trader.strategy_id,
                                "error": f"{exc.__class__.__name__}: {exc}",
                            },
                            sort_keys=True,
                        )
                    )
                    if not args.watch:
                        raise

                try:
                    live_price = trader.broker.current_price(trader.symbol)
                    observed = trade_path.observe_open_positions(trader.symbol, float(live_price))
                    print(
                        json.dumps(
                            {
                                "event": "TRADE_PATH_OBSERVATION",
                                "source": "futures_live_price",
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
