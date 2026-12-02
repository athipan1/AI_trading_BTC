# Spot Triple EMA: legacy triggered position recovery

## Incident

The legacy price monitor treated an intrabar touch of the EMA50 risk reference as a completed stop event. The auto trader subsequently loaded the unresolved record and attempted to update its stop, which is only legal for OPEN positions. A local SL_HIT or TP_HIT is not exchange execution evidence.

## Runtime behavior

* The legacy monitor skips engine-managed fixed and EMA exits, including pending legacy notifications.
* Triple EMA keeps a triggered position reserved and returns POSITION_RECONCILIATION_REQUIRED without submitting BUY/SELL, updating the stop or synthesizing realized PnL.
* A dynamic exit with a non-FILLED SELL acknowledgement enters the existing uncertain-attempt halt path and retains the exchange order ID when supplied.
* Baseline OCO, futures, legacy software_tp_sl alerts, research and accounting are unchanged.

## Existing affected position

1. Stop any old legacy monitor instance before restarting the updated code. Do not delete state or clear an uncertain order attempt.
2. Back up the real PositionStore and strategy-specific AutoTradeStateStore paths, with the writers stopped. Record the local entry order ID, status, quantity, symbol, timestamps and any order attempt ID.
3. From the same Testnet account and credentials, run the existing read-only orphan audit (no --apply):

   ```sh
   python -m scripts.quarantine_spot_testnet_orphan --position-store state/binance-testnet-positions.json --order-id ENTRY_ORDER_ID
   ```

   This audit was built for fixed TP/SL. NOT_ELIGIBLE for an EMA position is expected; the entry and history evidence is diagnostic only. Do not use its quarantine apply option for dynamic EMA.

4. Inspect signed Binance Spot Testnet order and trade history for the specific entry ID and any independently attributed SELL order ID. Check symbol, side, exchange status, executed quantity, actual trades, timestamps, other strategies' positions and outstanding orders. An account balance, price touch, unrelated SELL, or empty/truncated history is not sufficient evidence of closure or safety to resell.
5. If a fully executed and attributable exit is independently verified, reconcile the specific order/fills via an operator-reviewed recovery procedure using PositionStore and PositionFillReconciler; do not fabricate price or PnL. If the position is proven still held, an operator-reviewed state recovery is necessary before the closed-candle engine can manage it again. If evidence is missing or contradictory, leave it reserved and investigate. This patch intentionally does not provide an automatic state reset or automatic SELL.
6. Verify the new runtime reports POSITION_RECONCILIATION_REQUIRED instead of CHECK_ERROR for an unresolved legacy EMA position. For a normal OPEN EMA position, verify it updates the risk reference only on a closed candle and exits only on the strategy signal with a confirmed SELL acknowledgement.

The patch does not resolve an actual account position without exchange evidence. Do not interpret a reduction in errors as proof that the BTC exposure is closed.
