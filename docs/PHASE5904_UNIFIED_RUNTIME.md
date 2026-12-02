# Phase 5.9.0.4 — Unified Restricted AI Runtime (native Termux)

The existing trusted Restricted Client is now an opt-in service in the Termux
stack. Docker/Compose is unchanged; no AI service is installed there.
Do not run the full Hermes Agent on the trading UID. No OS isolation is
claimed. Only the trusted fixed-command client is managed; no model-controlled
commands, trading, promotion, approval, filesystem paths or shell access.

- btc-start: existing trading, research and office startup; start the existing
  exporter, then request managed AI startup if enabled.
- btc-stop: request AI stop before exporter and other services. A stop timeout
  or manual client is reported; the existing trading shutdown proceeds.
- btc-status: show separate supervisor/client states; no remote API request.
- btc-restart: existing full stack restart (avoid during open positions unless
  intentionally doing full maintenance).
- btc-ai-enable / disable: interactive local opt-in/out; enable starts AI,
  disable requests stop. Existing private restricted-ai.json is reused.
- btc-ai-start / stop / restart / status: AI only. No trading restarts.

Default disabled even if previous configuration exists. Managed launches are
FREE_ONLY, ZDR required; no paid flag or arbitrary command is passed. Wrapper
uses env -i; detached child uses the existing clean_environment allowlist.
Phase 5.9.0.4.1 preserves only the known native Termux exec loader for the
trusted launcher parent, captured before loading trading .env. The detached
child still receives no LD_PRELOAD or LD_LIBRARY_PATH. Arbitrary loaders and
lists are not accepted. This is a compatibility fix, not an OS sandbox.
No Trading .env sourcing in the AI launcher. A fixed private lease held by the
supervisor and the existing shared client lock prevent duplicate launches.
No PID files or signals for managed lifecycle; stop removes a private run
marker and waits up to 30 seconds. A pending network call may finish before
the client sees stop; STOPPING is not a successful shutdown. Manual clients
are never adopted, killed or reported as managed. Stop the manual client
yourself before enabling. Status differentiates STARTING, RUNNING, DEGRADED,
BACKOFF, FAILED, STOPPING, MANUAL_RUNNING, STOPPED and DISABLED. RUNNING means
startup verified the configured Discord channel and initial poll; it is not
proof of LLM availability or fresh research.

Transient startup errors (0, 429, 5xx) retry at most three attempts, with
60-second backoff. Existing polling handles transient remote failures in
place. Auth/access failures and unexpected failures after readiness stop
rather than restart and reset request budgets. Unexpected supervisor death
is FAILED when run is still requested; explicit restart is required. No
Android process-kill survival guarantee or automatic boot persistence.
Private service log: ~/.local/state/btc-hermes/restricted-managed.log.
No external network health checks in btc-status. No changes to OOS, trading,
execution, approvals, exporter or full Hermes policy.

## Migration and acceptance after merge

Stop only the old manual Restricted Client before starting the managed
service. For a foreground session, Ctrl+C in that session. For the previous
nohup method, inspect its PID and full command line first; stop only that
confirmed process (never signal an arbitrary stale PID). Do not run
btc-stop to migrate AI.

```bash
cd ~/AI_trading_BTC
git pull --ff-only origin main
python -m pytest tests/test_phase5904_client_runtime.py tests/test_phase59031_model_router.py tests/test_phase5903_restricted_client.py tests/test_phase5901_unified_security.py -rs
bash scripts/install_btc_commands.sh
btc-ai-status
btc-ai-enable
# Enter ENABLE MANAGED AI when prompted.
btc-ai-status
btc-status
```

If still STARTING, check status again after Discord startup. Confirm
MANUAL_RUNNING is not present; do not start another manual client.
Send !btc help, !btc status, !btc analyze and !btc models in the configured
private Discord channel. NO_ELIGIBLE_MODEL + local report is valid; live LLM
success is not assumed. Check that forbidden commands are ignored. Then
run btc-ai-stop, btc-ai-status, btc-status (trading PIDs unchanged), followed
by btc-ai-start and verify status/Discord again. Repeat btc-ai-start to verify
idempotence. No need to reset credentials or data. Test full stack restart
only during an intentional maintenance window. Native hardlink cases can
skip on Android; metadata tests remain. CI uses mock APIs and offline
subprocess tests, not real credentials or real provider calls.

## Native Termux startup fix (5.9.0.4.1)

The Android reproducer failed with PermissionError/errno 13 when the Python
parent had no Termux exec loader, and passed with the known loader present.
After CI and merge, update the checkout and reinstall aliases. If previously
enabled but FAILED, use btc-ai-start (no credential reset or new opt-in).
Confirm RUNNING, both locks active, FREE_ONLY and ZDR required; verify Discord
and AI-only stop/start while trading processes stay unchanged. Linux CI cannot
reproduce Android exec restrictions; the native-only offline probe skips there.
