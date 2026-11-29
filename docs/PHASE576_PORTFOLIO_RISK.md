# Phase 5.7.6 — Portfolio Risk & Capital Simulation

Research-only. Two separate virtual accounts compare canonical Triple EMA Long/Short
against frozen Candidate V2 Long/Short on the same contiguous historical discovery
H1 candles. Each account shares capital between its own strategies; no sharing
between the control and candidate. No production broker, position store,
frozen policy, OOS artifact or Promotion Gate is changed.

## Assumptions (illustrative, not deployment parameters)

- Initial capital 10,000 USDT; risk per trade 1%, total reserved initial stop risk
  2%, gross collateral cap 90%, latched drawdown breaker 10%, quantity cap 1 BTC.
- Sizing uses next-open adverse fill, initial stop distance, normal stop slippage,
  and round-trip fees. Cap by shared capital and risk budget; no leverage.
- Exit/stop semantics reuse Phase 5.7.5. At the open, gap stops and pending exits
  settle before entries; strategy IDs determine simultaneous allocation priority.
  Intrabar profits never fund another entry at that same bar open.
- Drawdown sampled at open and close and entry/exit stages. Breaker blocks new
  entries permanently for that run, while existing protective exits continue.
- Open trades remain marked to market, never invented as closed. Funding is
  the existing optional static 8-hour sensitivity only.
- Base and cost-stress scenarios compare both accounts independently; cost
  stress doubles fees and triples slippage assumptions within Phase 5.7.5 limits.
- Uses Spot H1 data by default; shorts are synthetic and fully collateralized.
  No real margin tiers, liquidation, futures mark/index price, historical funding,
  order book depth, exchange quantity rounding, or intrabar equity extrema.
  Gap losses can exceed planned risk; existing exposure can exceed limits after
  price moves. Limits restrict admission, not guaranteed worst-case losses.
- Complete contiguous data required: missing bars invalidate the entire run.
  The report is exploratory historical discovery only, not fresh OOS.

## Termux / VPS

Use the existing frozen manifest and an exclusive UTC end at or before discovery
cutoff and strictly before freeze. Choose a new report filename every run.

```bash
cd ~/AI_trading_BTC
PYTHONPATH=. python scripts/run_phase576_portfolio.py \
  --since 2026-06-01 --until 2026-07-01 \
  --manifest state/research/phase572_v2_manifest.json \
  --report state/research/phase576_june2026_portfolio.json
```

Dates are examples; verify the actual manifest cutoff first. At most 5,000 H1
candles per run. Optional offline input uses the Phase 5.7.5 raw candle schema
via `--ohlcv-json`. No API credentials are required. The report includes
manifest/policy/data hashes, four scenario accounts, realized and marked PnL,
sampled equity/drawdown, open and closed positions, and rejections.

```bash
pytest -q tests/test_phase576_portfolio.py
ruff check app/research/portfolio_simulation.py app/research/portfolio_study.py \
  scripts/run_phase576_portfolio.py tests/test_phase576_portfolio.py
```

Future phases should add genuine Futures mark/index prices, funding and maintenance
margin/liquidation modeling, independent prospective validation and read-only
Hermes3D presentation. Do not use this historical report to retune frozen V2.
