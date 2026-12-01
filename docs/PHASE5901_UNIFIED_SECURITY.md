# Phase 5.9.0.1 — Unified Runtime Security Hardening

Decision: same phone, same Termux UID, same project. This does NOT create OS
isolation. A general-purpose Hermes Agent running under that UID could read
.env, inspect other processes, modify the approval DB or open local sockets.
No config, prompt, venv, PRoot, TTY or chmod can make arbitrary code safe under
the same UID. The existing security_probe remains unchanged. Full Hermes
remains blocked for same UID; no bypass flag and no new launcher.

## Restricted mode

For a future trusted fixed-function OpenRouter/Discord client, expose only
RestrictedGateway.dispatch / dispatch_json. The model is remote data, not
local executable code. The trusted client must never run model output,
invoke dynamic tools, import untrusted plugins, accept model-controlled paths,
URLs, commands or launch Hermes. No network or provider integration in this
phase. The gateway is a Python boundary for that trusted client, not a
security boundary for an already-compromised same-UID process.

Only three zero-argument requests are allowed:
- get_research_status
- get_research_memory
- propose_memory_capture (digest only; never creates or approves a request)

Request must be an exact JSON object with tool and empty arguments. Duplicate
keys, extra fields, path/command/URL arguments and unknown tools are denied.
Input capped at 2048 bytes. Errors and logs never echo rejected user input.
Only research.json and memory.json in the trusted private root may be opened.
No symlinks, hardlinks, FIFOs, device files or public-mode artifacts. Files
are opened relative to the validated directory descriptor, validated again
after open, then bounded and re-projected. Snapshot age remains enforced.
No read of .env, no approval, no writes, no trading authority. Existing
snapshot/MCP parsers are reused. This does not protect against an arbitrary
same-UID attacker who can replace trusted code or create forged data.

## Local acceptance after merge (does not require restarting trading)

From the existing trusted Termux:
```bash
cd ~/AI_trading_BTC
python -m pytest tests/test_phase5901_unified_security.py
python -m app.integrations.hermes_agent.restricted_gateway capabilities
python -m app.integrations.hermes_agent.runtime enable
btc-status
printf '%s' '{"tool":"get_research_status","arguments":{}}' | \
  python -m app.integrations.hermes_agent.restricted_gateway request
printf '%s' '{"tool":"read_file","arguments":{"path":".env"}}' | \
  python -m app.integrations.hermes_agent.restricted_gateway request
```
On Android Python builds without os.link, two native hardlink fixture cases
are skipped with an explicit reason. Four portable metadata tests still
exercise the production st_nlink guard for both snapshot and memory
(including zero and multiple links); Linux CI retains the real hardlink cases.
Do not remove the production guard. Optional MCP tests may also skip if MCP
is absent locally; dedicated bridge CI installs it.

The final command must return DENIED and exit 1, never open .env. The
capabilities command must say same_uid_os_isolation=false and full
Hermes BLOCKED_REQUIRES_ISOLATION. btc-status reports restricted capability,
not a running Agent. The trusted exporter must be enabled and fresh for
AVAILABLE. If read_fixed OS flags/dir_fd are unsupported, status fails closed.
Do not print credentials or start a general-purpose Agent to test this.

Optional approved memory handoff on the same trusted UID, after existing
local approval workflow (not required for the security acceptance):
```bash
umask 077
root="$HOME/.local/state/btc-hermes"
tmp="$(mktemp "$root/.memory.XXXXXX")"
if python -m app.integrations.hermes_agent.approval memory > "$tmp"; then
  mv -f "$tmp" "$root/memory.json"
else
  rm -f "$tmp"
fi
```
No model write or direct DB access. A TTY is not strong identity authentication
against same-UID malicious code; all full-agent launch restrictions remain.

## Next phases

Integrate a constrained, trusted OpenRouter/Discord client with no general
Hermes runtime on this UID. It must check exact Discord identity, use separate
AI credentials, prevent tool invocation except through this gateway, and
never interpret output as a command. Full Hermes requires a genuinely
isolated UID and network or another machine. No claim of OS protection or
live Discord/OpenRouter integration is made by this PR. Existing trading,
risk, OOS, shadow, and promotion logic is unchanged. 
