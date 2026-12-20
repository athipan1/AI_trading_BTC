# Native Binder runtime diagnostics (0.8)

Physical v7 Probe reported UNVERIFIED during the unarmed handshake. The
cause is not yet established. A likely defect is rejecting all nonzero
incoming Binder flags, including platform internal synchronous flags.
Reject one-way calls, still require a reply, enforce size, descriptor,
caller UID, certificate, session, HMAC and replay checks. No new permissions.

Probe reports fixed stage and error categories, never exception messages,
keys or frame contents. Gateway exposes a single bounded last diagnostic.
This diagnostic is not authenticated evidence of a particular caller.

After CI 4/4, update both APKs using existing distinct signing keys.
Repeat unarmed handshake: require HANDSHAKE_DENIED and Gateway NOT_ARMED.
If UNVERIFIED persists, capture both fixed diagnostic reports. Only after
negative control passes, arm and run the five synthetic exchanges, compare
Gateway audit, stop and expiry checks. No real credentials or trading.
Termux integration remains UNVERIFIED; deployment remains BLOCKED.
