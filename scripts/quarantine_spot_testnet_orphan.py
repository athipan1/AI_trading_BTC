from __future__ import annotations

import argparse
import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

from app.auto_trading.state_store import AutoTradeStateStore
from app.auto_trading.writer_lease import WriterBusy, required_writer
from app.execution.binance_testnet import BinanceTestnetBroker
from app.monitoring.position_store import PositionStore
from app.monitoring.spot_orphan_recovery import SpotOrphanAuditService

CONFIRM_TOKEN = "BINANCE_SPOT_TESTNET_ORPHAN_QUARANTINE"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Audit or explicitly quarantine a local Spot position after proven "
            "Binance Spot Testnet exchange-history discontinuity."
        )
    )
    parser.add_argument("--position-store", default="state/binance-testnet-positions.json")
    parser.add_argument("--order-id", required=True)
    parser.add_argument("--baseline-state", default="state/binance-testnet-auto-baseline.json")
    parser.add_argument("--triple-ema-state", default="state/binance-testnet-auto-triple-ema.json")
    parser.add_argument("--writers-stopped", action="store_true")
    parser.add_argument("--confirm-account-discontinuity", action="store_true")
    parser.add_argument("--pid-dir", default="runtime/pids")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", default="")
    return parser.parse_args()


def assert_managed_writers_stopped(pid_dir: Path) -> None:
    for name in ("spot-auto", "spot-monitor", "trading-runtime"):
        pid_file = pid_dir / f"{name}.pid"
        if not pid_file.exists():
            continue
        pid = int(pid_file.read_text().strip())
        if pid <= 0:
            raise RuntimeError(f"invalid PID for {name}")
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        except PermissionError as exc:
            raise RuntimeError(f"cannot verify {name} is stopped") from exc
        raise RuntimeError(f"stop {name} before EMA quarantine")


def main() -> int:
    args = parse_args()
    try:
        if args.apply:
            with required_writer("spot"):
                return _run(args)
        return _run(args)
    except WriterBusy as exc:
        raise SystemExit(str(exc)) from exc


def _run(args: argparse.Namespace) -> int:
    store_path = Path(args.position_store)
    store = PositionStore(store_path)
    broker = BinanceTestnetBroker(
        os.environ.get("BINANCE_TESTNET_API_KEY", ""),
        os.environ.get("BINANCE_TESTNET_API_SECRET", ""),
        max_order_notional_usdt=float(
            os.environ.get("BINANCE_TESTNET_MAX_NOTIONAL_USDT", "25")
        ),
    )
    state_stores = {
        "baseline": AutoTradeStateStore(args.baseline_state),
        "triple_ema": AutoTradeStateStore(args.triple_ema_state),
    }
    service = SpotOrphanAuditService(
        broker=broker, position_store=store, state_stores=state_stores,
    )
    audit = service.audit(order_id=str(args.order_id))

    if not args.apply:
        print(
            json.dumps(
                {
                    "state": (
                        "ELIGIBLE_FOR_QUARANTINE"
                        if audit["eligible_for_quarantine"]
                        else "NOT_ELIGIBLE"
                    ),
                    "mutation_performed": False,
                    **audit,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.confirm != CONFIRM_TOKEN:
        raise SystemExit(f"--apply requires --confirm {CONFIRM_TOKEN}")
    if audit["eligible_for_quarantine"] is not True:
        raise SystemExit("refusing quarantine because exchange-history proof is incomplete")

    dynamic = audit["evidence"]["local_exit_mode"] == "close_below_ema50"
    if dynamic:
        if not args.writers_stopped or not args.confirm_account_discontinuity:
            raise SystemExit(
                "EMA apply requires --writers-stopped and --confirm-account-discontinuity"
            )
        assert_managed_writers_stopped(Path(args.pid_dir))

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = store_path.with_name(
        store_path.name + f".before-orphan-quarantine-{stamp}.bak"
    )
    if not store_path.exists():
        raise SystemExit(f"position store does not exist: {store_path}")
    shutil.copy2(store_path, backup)
    state_backups = []
    if dynamic:
        for state_store in state_stores.values():
            source = state_store.path
            target = source.with_name(source.name + f".before-orphan-quarantine-{stamp}.bak")
            shutil.copy2(source, target)
            state_backups.append(str(target))
        assert_managed_writers_stopped(Path(args.pid_dir))

    reason = (
        "current Binance Spot Testnet account no longer exposes the entry order, "
        "entry fills, or protective-order lineage; local position quarantined "
        "without synthesizing an exchange exit or realized PnL"
    )
    position = service.quarantine(
        order_id=str(args.order_id),
        reason=reason,
        audit=audit,
        operator_confirmed_discontinuity=args.confirm_account_discontinuity,
    )
    print(
        json.dumps(
            {
                "state": "EXCHANGE_HISTORY_LOST",
                "mutation_performed": True,
                "backup": str(backup),
                "state_backups": state_backups,
                "order_id": str(args.order_id),
                "position_status": position.get("status"),
                "reconciliation_status": position.get("reconciliation_status"),
                "exit_order_id": position.get("exit_order_id"),
                "exit_price": position.get("exit_price"),
                "gross_realized_pnl": position.get("gross_realized_pnl"),
                "net_realized_pnl": position.get("net_realized_pnl"),
                "evidence": position.get("orphaned_evidence"),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
