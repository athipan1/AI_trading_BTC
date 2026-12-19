# Credential isolation and operator fence preparation

Run python -m app.auto_trading.futures_isolation inspect to compare configured
Spot, Futures and optional observer credential components without printing them.
Distinct configured values are not evidence of distinct accounts or permissions.
Optional BINANCE_FUTURES_OBSERVER_API_KEY and BINANCE_FUTURES_OBSERVER_API_SECRET
are used only by the explicit probe command, with existing Demo GET exposure
checks. Do not paste secrets into chat or command history. Both commands exit 1.

The existing retirement intent now inhibits new invocations of the updated
Futures runner before trader construction. Missing/unavailable gate also blocks.
This is cooperative startup inhibition, not a fence against running interpreters,
old checkouts, direct broker calls, or a concurrent launch already admitted.
No existing process is stopped. Do not remove the intent to bypass the gate.

Operator workflow: inspect credential separation, establish a separate observer
via supported Demo account controls, verify account identity and permissions
through authoritative exchange evidence before any credential change. The probe
only demonstrates read access and observed exposure; it cannot prove read-only
permissions, same account, or revocation. No actual operator credential mutation
or termination is authorized by this phase. Keep DRAIN and preserve all journals.
