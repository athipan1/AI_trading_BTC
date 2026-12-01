# Phase 5.9.0.3 — Restricted OpenRouter & Discord

A fixed-function trusted client on the same Termux UID. This is NOT the
general-purpose Nous Hermes Agent; that remains blocked under the same UID.
The model receives sanitized research data only and can return advisory text.
No tool calls, plugins, command execution, arbitrary URLs, file access, trading,
approvals, automatic training, or policy changes. Existing exporter/approval
ledger and restricted gateway are reused. No live connection is enabled by
installing or merging the code.

## Discord setup

Use https://discord.com/developers/applications to create a dedicated bot.
Enable Message Content Intent for prefix commands (required even for REST
message content; Discord may require approval). Invite only to a private
server/channel; grant View Channel, Read Message History and Send Messages
only in the intended text channel. Do not grant Administrator. Disable
public/discoverable channel visibility, and ensure no unauthorized member can
read it. The client verifies server/channel IDs and channel type, not the
entire permission ACL. Copy Server ID, Channel ID, and your User ID using
Developer Mode. Never paste the bot token or API key into Discord/chat or Git.

## OpenRouter setup

Create a dedicated, budget-limited key at https://openrouter.ai/keys.
Choose an explicit model slug from https://openrouter.ai/models. The client
requests provider data_collection=deny and zdr=true; if no provider supports
the model and these constraints, analysis fails closed. This is a request
for zero-retention routing, not an independent guarantee of provider behavior.
Only use research data you authorize sending to the provider. Review
https://openrouter.ai/docs/api/api-reference/chat/send-chat-completion-request
and Discord message-content intent documentation.

## Termux acceptance (after merge)

Existing Python httpx dependency is reused; no MCP installation needed for
this client and no native Discord SDK required. If httpx is unavailable,
install only it with python -m pip install 'httpx>=0.28,<1'. Do not upgrade
all trading dependencies. In trusted Termux:

```bash
cd ~/AI_trading_BTC
python -m pytest tests/test_phase5903_restricted_client.py
python -m app.integrations.hermes_agent.restricted_client setup
python -m app.integrations.hermes_agent.restricted_client check
```

Setup asks for numeric Discord IDs, explicit OpenRouter model and hidden AI
credentials; writes only ~/.local/state/btc-hermes/restricted-ai.json with
0600 permissions via atomic replacement. No trading .env sourced or read.
Check verifies configured Discord channel only, not OpenRouter model/key or
private channel ACL. Only after the local tests and channel permissions pass,
run in a new Termux session:

```bash
cd ~/AI_trading_BTC
python -m app.integrations.hermes_agent.restricted_client run
```

Foreground; Ctrl+C stops only this client. Single-instance flock. Trading
continues independently. No btc-start integration in this phase. Keep the
existing exporter running; stale or missing snapshot prevents paid analysis.

## Commands in the authorized Discord channel

- !btc help — fixed command list
- !btc status — deterministic current research status, no paid LLM call
- !btc analyze — Thai advisory summary of fresh snapshot via OpenRouter
- !btc memory — approved memory count/latest capture, no LLM call
- !btc propose — digest only, no DB mutation; approve locally using Phase 5.9.0.2
  workflow (docs/PHASE591_SECURE_HERMES.md). If refreshed, propose again.

Exact commands only; no free-form text, attachments, edited messages, bots,
webhooks, DMs, other channel or unauthorized user. Discord REST polls newest
20 messages every 5 seconds; ignores backlog at startup, older than 120s
and already seen message IDs. Under bursts messages may be missed; not a
durable delivery queue. No automatic retry of a paid call or send. Remote
errors are sanitized; 401/403/404 stop the client; other failures back off.
Analysis limited to 500 completion tokens, one per minute and ten per hour
per running process. Restart resets rate budget; enforce hard spend limit
at OpenRouter independently. No user message text is sent to OpenRouter.

The same UID is not an OS sandbox; trusted code and installed dependencies
can still access files. Never install or launch full Hermes, arbitrary
plugins, or an untrusted local agent on the trading UID. Discord user
allowlist is not a secure approval channel. No post-merge live credential,
network or security acceptance has been claimed. Test with the intended user,
a different user, a different channel, and a forbidden command; only the
intended user in the intended channel may receive a response. Confirm a
real !btc analyze call succeeds or reports an explicit provider error.
