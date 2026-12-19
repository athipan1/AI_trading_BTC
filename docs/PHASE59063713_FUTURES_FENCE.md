# Credential fence and retirement intent preparation

The official Wallet GET /sapi/v1/account/apiRestrictions documents production
api.binance.com, not a verified USD-M Demo permission authority.
https://developers.binance.com/en/docs/catalog/core-trading-wallet/api/rest-api/account

Do not send Demo credentials to production, infer revocation from authentication
errors, or infer key permissions from account-wide canTrade. No permission mutation
or test order is implemented. Account-wide USD-M GET observations are attempted
without a symbol filter; Demo support must be validated on device. Other products
and account identity are not covered.

Run python -m app.auto_trading.futures_fence prepare only in DRAIN with a fresh
existing capture. It writes a separate private atomic intent bound to that exact
capture after repeated account-wide and local flat observations.
Run python -m app.auto_trading.futures_fence review to recheck the intent.
Both exit 1 intentionally. Repeated prepare never overwrites an intent; capture
renewal invalidates review. Do not delete the record to bypass a mismatch.
No stop transaction execution, signal, credential change, restart or resume is
authorized. A crash after persistence permits review only, not a stop retry.
A future trusted Demo permission authority and account identity proof, durable
launch inhibition and explicit operator authorization are required before actual
retirement. This record does not itself inhibit existing or new writers.
