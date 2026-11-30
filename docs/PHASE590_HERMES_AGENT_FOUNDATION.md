# Phase 5.9.0 — Hermes Agent Foundation

Advisory only, opt-in, no LLM call or process starts automatically. Existing
GET /research/operations is the sole source. A trusted operator exports a
bounded scalar allow-list; the isolated Hermes Agent reads a copy via one
zero-argument stdio MCP tool. The Agent is not a promotion gate, risk engine,
or execution engine. Phase 5.8.0 authorization and all frozen contracts remain
unchanged. No raw trade rows, logs, paths, IDs, free text, or credentials are
forwarded. Snapshot capture age is not evidence freshness; preserve source
states. Missing, stale (15 minutes), future or invalid snapshots fail closed.
An export failure leaves the last good snapshot until it expires.

## Operator-side acceptance (Termux / trading host)

Run only after CI review and merge. No authorization or watcher is required.

```bash
cd ~/AI_trading_BTC
python -m pytest tests/test_phase590_hermes_agent.py
mkdir -p "$HOME/hermes-export"
chmod 700 "$HOME/hermes-export"
python -m app.integrations.hermes_agent.exporter --output "$HOME/hermes-export/research.json"
```

The operator controls this dedicated directory and output path; never use a
production state file as output. The exporter connects only to loopback port
8000 by default, uses GET with no redirects or proxy, and has bounded response
size and socket timeout. A 404 means the existing runtime is not serving the
research operations endpoint; do not start trading just to test the bridge.

## Agent-side acceptance (separate machine or properly isolated container)

Do NOT run a general-purpose Hermes Agent as the same Termux UID or as root
on the trading host. MCP tool annotations are advisory, not a security boundary.
The Agent's terminal, other tools, filesystem, and network must not reach the
trading runtime, broker, production repo, keys, Docker socket, or production
state. No shared credentials or host networking. Allow only necessary LLM
provider egress. Copy only the following source files into an isolated bridge
directory with the same package paths: app/integrations/hermes_agent/__init__.py,
snapshot.py and mcp_server.py (namespace packages are sufficient). Do not copy
exporter.py, .env, state, or the trading checkout. Transfer the sanitized
research.json via an operator-controlled channel and expose it read-only.
The Agent must not control the exporter, destination, or source clock.
No automatic transfer or scheduler is enabled in this phase.

Install Hermes Agent independently according to its official instructions:
https://hermes-agent.nousresearch.com/docs/getting-started/quickstart

Create a dedicated Python 3.12 MCP virtualenv on the isolated host; copy
deploy/hermes_agent/requirements.txt there and install it into that venv.
Merge deploy/hermes_agent/config.example.yaml into the isolated Hermes
profile's config.yaml, replacing absolute paths. Enable only after OS and
network isolation are verified. Do not configure other trading or shell tools.
See https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp

```bash
hermes mcp test btc_research
hermes chat
```

Ask Hermes: "Read get_research_status and summarize OOS, portfolio gate and
shadow status in Thai. If unavailable, stale, or unknown, report that. Do not
infer performance, change policy or authorize any action."

Acceptance: only get_research_status is discovered, no arguments or mutation
tools; locked Shadow remains locked; no secrets or text from raw artifacts
appear; a snapshot older than 15 minutes yields STALE and no data. Disconnect
the bridge by setting enabled: false and reloading MCP. The trading process
does not depend on it. Live Hermes and OS isolation need operator acceptance;
CI tests the Python bridge, not an installed Hermes profile or Termux.
