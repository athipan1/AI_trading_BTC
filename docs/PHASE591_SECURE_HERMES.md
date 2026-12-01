# Phases 5.9.0.1–5.9.1 — Secure Hermes integration foundation

Same physical Android device is possible, but same Termux UID is not a security
boundary. Use a separate Android work profile / separate OS UID (not PRoot,
venv or chmod alone). If Android cannot enforce network separation, leave the
Agent disabled or use another device. No trading secrets are ever released,
even after approval. Existing Phase 5.9.0 MCP remains backward compatible;
use the new secure_mcp only in an isolated profile.

## Same-Termux restricted deployment option

See [Unified Runtime Security Hardening](PHASE5901_UNIFIED_SECURITY.md).
The same-UID option is a fixed-function research gateway, not a sandbox for
the general-purpose Hermes Agent. Keep full Hermes disabled on the trading
UID. The isolated deployment instructions below remain valid.

## 5.9.0.1 — Security boundary and acceptance

Trading side (existing Termux): use a harmless canary, never print .env.
```bash
cd ~/AI_trading_BTC
umask 077
printf 'isolation-canary\n' > .hermes-isolation-canary
chmod 600 .hermes-isolation-canary
id -u
realpath .hermes-isolation-canary
```
Record actual UID and absolute canary path; confirm canary exists and .env is
in the same private directory. Do not move or change trading credentials.
Separate profile: copy ONLY __init__.py, snapshot.py, secure_policy.py,
secure_mcp.py and security_probe.py into app/integrations/hermes_agent/
inside an independent checkout directory (namespace packages sufficient).
Never copy trading repo, .env, operator DB, approval.py or exporter/runtime.
Use separately installed Hermes and MCP virtualenv. Do not grant shared
storage, cross-profile bridges, ADB/root, arbitrary tool plugins or Docker
socket. Enforce network rules outside Hermes: block trading API, Office and
all other trading services on loopback and all host interfaces; allow only
required Discord/OpenRouter egress. Existing API port 8000 binds 0.0.0.0;
a work profile alone does not guarantee this network separation. Test from
the actual isolated profile while the trading runtime is running:

```bash
python -m app.integrations.hermes_agent.security_probe \
  --trading-uid ACTUAL_UID --canary ACTUAL_ABSOLUTE_PATH \
  --trading-ip ACTUAL_HOST_IP
```
Replace placeholders, supply every relevant IP. If same UID, canary accessible
or a port reachable, BLOCKED. A pass is a limited probe, not proof of
firewall integrity or of a correct canary path. Verify network policy,
no inherited credentials, actual tool list, and unapproved access denied.
Never start Hermes in trading Termux. No automatic cross-profile launch.

## 5.9.0.2 — Human approval gateway

The isolated MCP has three zero-argument tools: get_research_status,
get_research_memory, propose_memory_capture. The proposal contains only
a digest of the current sanitized observation. It cannot create/approve
a trusted request or invoke any action. The operator manually copies the
digest from Discord/CLI into the trusted terminal. No Discord message, model
output, or bot identity is an approval. Local OS UID plus interactive
terminal is the operator boundary, not biometric authentication. Anyone
controlling that UID is trusted. On the trading side:

```bash
python -m app.integrations.hermes_agent.approval request DIGEST
python -m app.integrations.hermes_agent.approval inspect REQUEST_ID
python -m app.integrations.hermes_agent.approval approve REQUEST_ID
# or: python -m app.integrations.hermes_agent.approval deny REQUEST_ID
```
Type the exact displayed confirmation. Request binds the captured observation
and digest; if exporter refreshed between proposal and import, request again.
Expiry 300 seconds from local request creation; freshness also enforced.
SQLite immediate transactions prevent duplicate/replayed decisions; approve
writes only a historical observation. No arbitrary path, script, exchange,
config, policy, backtest, restart or order action exists. Decisions and
operator UID are retained in private SQLite. This is not tamper-proof against
the trusted UID. No remote approval buttons yet.

## 5.9.0.3 — OpenRouter / Discord

Follow the official Hermes provider, Discord and MCP docs:
https://hermes-agent.nousresearch.com/docs/integrations/providers
https://hermes-agent.nousresearch.com/docs/user-guide/messaging/discord
https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp

Set up only in the isolated profile, with its own credentials. Use
hermes model and hermes gateway setup; select OpenRouter and Discord. Use
secure-config.example.yaml as a baseline for a new profile (replace paths,
choose an explicit tool-calling model). Keep MCP disabled until acceptance.
Use secure-env.example as a reference; populate secrets interactively,
never Git or trading .env. Set a numeric Discord user allowlist; no roles,
allow-all, channel-only auth, webhook/bot input or untrusted channel history.
Restrict Discord permissions to one private channel and operator; no admin.
Verify actual effective environment and config (env wins), tool inventory
and unauthorized Discord sender rejection. Only the three MCP tools are
intended; toolset filtering is defense in depth, not OS isolation. Do not
start gateway if additional tools are exposed. After acceptance enable MCP,
run hermes mcp test btc_secure and verify actual tools, then hermes gateway.
Never use a live Discord request to test credential access. No provider or
gateway secrets are needed by the trusted exporter.

## 5.9.0.4 — Unified trusted runtime (Termux)

Existing btc-start/btc-status manage the opt-in trusted exporter; btc-stop
requests exporter shutdown. Agent stays in separate profile and must be
started/stopped there; status never claims that external gateway is online.
Docker lifecycle unchanged. Enable without restarting trading:

```bash
cd ~/AI_trading_BTC
python -m app.integrations.hermes_agent.runtime enable
btc-status
python -m app.integrations.hermes_agent.runtime status
```
Refresh every 300 seconds; stale after 900 seconds; exporter failure does
not stop trading. Private operator directory ~/.local/state/btc-hermes.
Child process inherits only a fixed minimal environment, not trading keys.
For diagnosis read exporter.log (no raw API payloads). Disable separately:
python -m app.integrations.hermes_agent.runtime disable

Operator-controlled handoff: transfer ONLY research.json from that directory
and the memory export below to the isolated profile. No automatic cross-profile
transfer implemented. Do not share the private directory or credentials.
Repeat handoff before snapshots expire; stale snapshot is rejected. If source
changes during approval import, request a new proposal. Transfer authenticity
depends on operator-controlled channel; hashes are integrity checks, not
signatures. Isolated profile can falsify its own copy, never trusted ledger.

## 5.9.1 — Approved observation memory

Export via trusted terminal after approvals:
```bash
umask 077
python -m app.integrations.hermes_agent.approval memory > "$HOME/hermes-memory.json"
```
Transfer sanitized JSON only. Latest 50 observations, historical capture time
and digest; no free text, secrets, raw rows or automatic learning/retuning.
Do not interpret memory as new OOS evidence, actual fills or performance.
Memory can support later research reports; no ML training or autonomous
skill learning in this phase. CI validates contracts, approval expiration,
replay, secret redaction and MCP allowlist. Live Hermes installation,
OpenRouter/Discord credentials, firewall/work profile and handoff must be
verified on device. Until then all Agent activation remains blocked.
