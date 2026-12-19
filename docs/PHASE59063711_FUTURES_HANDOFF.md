# Futures handoff preparation

Capture and review are separate operator commands:
python -m app.auto_trading.futures_handoff capture
python -m app.auto_trading.futures_handoff review

Capture is immutable, boot-bound, credential-bound and expires after 24 hours.
Review rechecks captured PID absence and flat state while holding cooperative
runner and market leases. A durable OFFLINE_OBSERVED record is historical
evidence only; every review repeats the checks. No automatic reset or overwrite.
Neither command authorizes stopping a process, starting a process, or trading.
Credential equality is not account UID proof. External clients and legacy
writers outside the captured PID remain unverified. Locks are released on return.
Do not stop the legacy process based on this capture. An independently verified
execution fence is still required. Existing full-stack handoff remains unchanged.
No Spot or Research state changes. Both commands exit 1 intentionally.
