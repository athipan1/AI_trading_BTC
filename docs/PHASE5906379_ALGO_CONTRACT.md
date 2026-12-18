# Binance USD-M algo contract review

Reviewed official documentation 2026-12-18:
https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/New-Algo-Order
https://developers.binance.com/docs/derivatives/usds-margined-futures/trade/rest-api/Query-Algo-Order

Reuse Journal V2 payloads. Request type maps to response orderType;
closePosition is a request string and response boolean. Query uses clientAlgoId.
No POST or DELETE implementation. The optional query uses the existing demo
broker and a credential-derived binding, not a verified exchange account UID.
It never mutates the journal or authorizes submission, cancellation or restart.
The existing broker flattens HTTP errors into RuntimeError, so those remain
unconfirmed; structured error classification is offline only for those errors.
Missing orders may be outside retention. FINISHED does not prove actual fills.
No actual demo request was performed by this phase's tests. Mock fixtures only.
Global writer ownership and actual exchange acceptance remain unresolved.

Run: python -m pytest tests/test_phase5906379_algo_contract.py -rs
