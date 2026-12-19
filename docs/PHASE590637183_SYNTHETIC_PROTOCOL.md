# Phase 5.9.0.6.3.7.18.3

Offline protocol prototype, not an authenticated cross-process transport.
The existing ObserverPolicy and CanaryVault are unchanged. No permissions,
exported components, exchange credentials, sockets or broker integration added.

Each in-memory session generates a random 256-bit HMAC key. Frames consist of
an eight-byte big-endian positive sequence, 1–256 operation bytes, and a
32-byte HMAC-SHA256 tag with a fixed request domain prefix. Authentication
uses constant-time tag comparison. Strictly increasing sequence numbers
reject replay within a session; new sessions use independent keys.
Only the existing exact exposure operation is accepted. All responses retain
BLOCKED and false authority flags. No actual exposure is queried.

Six attempts (including malformed frames) per session; session expires after
15 seconds of monotonic time. This is a session budget, not a global network
rate limiter. No blocking I/O is performed; the expiry is not a socket timeout.
The synthetic frame generator shares the session in-process and is not a
production client authentication mechanism. No response authentication,
key provisioning or cross-UID transport is claimed. These require a separate
review and device tests before enabling any external interface.

UI applies system bar and cutout insets on API 30+ and displays the local
protocol self-test. Keep the existing signing key when updating the APK.
No real credentials, runtime restart, order submission or safety gate changes.
