# Durable protective order journal (offline)

Journal uses existing private atomic JSON and lifecycle locking primitives.
Use a dedicated private directory, not the production maintenance directory.
One intent is retained per directory; no automatic replacement or deletion.
Prepare and begin persist before returning. Recovery converts SUBMITTING
to UNKNOWN and blocks both legs until normalized identity evidence resolves
ambiguity. No exchange requests are implemented.

Account binding and observations are simulated caller inputs, not verified
exchange evidence. The journal stores identity and quantity, not complete
trigger payloads. No global ownership, production entry fence, cancellation,
actual accounting, or runtime restart authorization is provided. Local
locking only protects cooperating callers using the same directory.
Missing/corrupt storage must not be treated as proof of no exchange order.
No live integration until account scope, durable full payload, exchange
contract, and exclusive ownership are independently established.

Tests:

    python -m pytest tests/test_phase5906377_protective_journal.py -rs
