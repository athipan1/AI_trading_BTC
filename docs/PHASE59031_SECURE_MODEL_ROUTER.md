# Phase 5.9.0.3.1 — Intelligent Model Router and Secure Fallback

The fixed-command client now uses SecureModelRouter rather than directly
calling its configured model. Existing configuration and credentials are
unchanged. Default FREE_ONLY: the saved model is only a preference, not
permission to spend. No automatic paid fallback.

Discovery intersects OpenRouter's text-chat catalog with its ZDR endpoint
catalog. Require an explicit model ID, text input/output, chat completions,
max_tokens support in both catalogs, and zero reported prices for free
models. Reject specialized decider/toolcall/rerank/classify/embedding models.
Require :free suffix as a conservative additional safeguard. Catalogs alone
do not establish answer quality or provider availability. Fail closed on
missing metadata, malformed responses, oversize responses or no candidates.
Never fetch URLs from catalog entries. Catalog cache: five minutes;
failed discovery: one minute, no stale cache reuse.

Every completion requests data_collection=deny, zdr=true,
require_parameters=true, allow_fallbacks=false and max_price caps.
Free caps are zero for prompt/completion/request/image. No tools/plugins.
Only sanitized fresh research snapshot is sent by the existing client.
ZDR is a requested routing constraint, not independent provider attestation.
Set account-level ZDR, disable logging/plugins as appropriate, and set a
dedicated key spending limit independently; provider pricing and account
settings are outside local control. No local code execution from model output.

At most two completion requests per command, fallback only on HTTP 404;
skip a model returning 404 for 15 minutes. Stop on auth/billing/quota,
other HTTP errors or ambiguous failures, with 60-second global cooldown.
At most ten completion attempts per rolling hour per process (including
failed attempts), plus existing one-command-per-minute limit. Restart
resets in-memory budget/cache. If no eligible route, return the existing
deterministic local report, with explicit router reason and no AI claim.

## Local acceptance after CI and merge

Stop only the foreground restricted client with Ctrl+C before updating.
Keep trading and snapshot exporter running.

```bash
cd ~/AI_trading_BTC
git pull --ff-only origin main
python -m pytest tests/test_phase59031_model_router.py tests/test_phase5903_restricted_client.py -rs
python -m app.integrations.hermes_agent.restricted_client models
python -m app.integrations.hermes_agent.restricted_client run
```

models performs metadata discovery only, no completion. Empty candidate
list is a valid fail-closed outcome; DISCOVERY_FAILED means metadata error.
In the configured private Discord channel send !btc models, !btc status,
then !btc analyze. !btc models shows cached status only; no remote call.
Check that forbidden commands remain ignored. AI replies label the requested successful model;
unavailable replies remain local evidence. No credential reentry needed.

Optional paid mode is explicit local operator action ONLY. First configure
the exact approved paid model through existing setup; then run with
--allow-configured-paid. Never enable this from Discord. Free routes still
come first. Only the configured paid model may be tried, if catalog prices
are within USD 1/M prompt and 5/M completion and no positive request/image/
other reported charge except bounded input cache prices. Request price
caps are sent as a second layer. Operator must independently approve actual
budget and configure key spend limit. This flag is off by default and
not persisted. No paid mode has been activated by this change. The low-level OpenRouter
transport is retained for trusted diagnostics; only the routed client
applies this discovery and cost policy.

No real OpenRouter inference or Termux acceptance is asserted by mocked
CI tests. No changes to trading, approvals, memory, OS isolation, or
btc-start service management. Full Hermes remains blocked on the trading UID.

References: OpenRouter GET /api/v1/models, GET /api/v1/endpoints/zdr,
and https://openrouter.ai/docs/guides/routing/provider-selection .
