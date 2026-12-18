# Offline payload recovery

Version 2 extends the existing journal with immutable tuple payloads and a
SHA-256 checksum binding identity, quantity and both payloads. Version 1
remains readable but cannot submit through the simulator. The checksum is
not authentication against an actor able to rewrite the entire journal.

The simulator retains accepted orders in memory independently of Journal
instances. A lost response leaves SUBMITTING on disk; recovery queries the
simulator by account and client ID, compares the full payload, and never
resubmits. Missing query results remain UNKNOWN. This models a client
restart, not a durable exchange or actual OS crash. No live network adapter,
verified Binance contract, global writer fence, cancellation or restart
authorization is implemented. Payload fields are candidate contract fields.

Run: python -m pytest tests/test_phase5906378_payload_recovery.py -rs
