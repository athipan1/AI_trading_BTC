# Observer bootstrap

Configure a separate Demo observer using the exchange's supported account controls.
Supply BINANCE_FUTURES_OBSERVER_API_KEY and BINANCE_FUTURES_OBSERVER_API_SECRET
through a private environment, never command arguments, chat or Git.
Run futures_isolation inspect first. Then run:

    python -m app.auto_trading.futures_observer bootstrap
    python -m app.auto_trading.futures_observer review

Both commands exit 1 intentionally. Bootstrap writes a private evidence record
bound to the existing capture, retirement intent and observer credential.
Review requires evidence no older than 300 seconds and repeats account-wide GET
checks with both credentials. Changing the capture or intent invalidates evidence.
Matching flat snapshots do not establish account identity or read-only permission.
No supported authoritative Demo permission/revocation contract is established
here. Consequently no fence, stop, handoff, restart or submit authorization is
granted. Existing retirement and launch gates remain unchanged. Do not revoke
credentials or stop processes based on this evidence alone. No order probes.
