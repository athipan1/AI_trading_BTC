# Phase 5.9.0.5.8 — LINE retirement and Hermes Discord cutover

Native Termux only. This phase adds a read-only operator verification CLI and a
staged cutover procedure. It does not change notification defaults for existing
deployments, delete credentials, restart processes, or modify trading, risk,
positions, research evidence, deduplication state, or promotion gates.

## 1. Preflight (before touching configuration)

Use the private alert channel and permissions described in
[Phase 5.9.0.5.1](PHASE59051_HERMES_NOTIFICATIONS.md). Review effective guild
permissions, including administrators. From the native repository checkout and
its usual Python environment:

```sh
python -m pytest tests/test_phase59058_notification_cutover.py tests/test_phase59051_hermes_discord.py tests/test_phase5905_discord_webhook.py
read -r -p 'Private Discord alert channel ID: ' ALERT_ID
python -m app.notifications.hermes_discord --test-channel "$ALERT_ID"
```

Require confirmed delivery and visually verify the message arrived in the
correct private channel. No account or order details are sent in this test.
Stop here on failure. Do not use the command channel.

## 2. Stage both configurations at a safe maintenance point

Check reconciliation, protection of any open positions, unresolved orders,
duplicate processes and scheduled research jobs. Do not stop a necessary risk
monitor or restart an unprotected position. Keep local LINE credentials
temporarily for rollback; never upload a backup or print secret values.

Use the local private editor to replace existing assignments (do not append
duplicates) in the checkout's .env:

```dotenv
BTC_NOTIFICATION_CHANNEL=HERMES_DISCORD
BTC_HERMES_ALERT_CHANNEL_ID=REPLACE_WITH_VALIDATED_CHANNEL_ID
```

Use the same channel in the actual Phase 5.6.2 scheduler config
(default: ~/.config/ai_trading_btc/phase562_daily.env, or PHASE562_CONFIG):

```sh
export BTC_NOTIFICATION_CHANNEL=HERMES_DISCORD
export BTC_HERMES_ALERT_CHANNEL_ID=REPLACE_WITH_VALIDATED_CHANNEL_ID
```

The daily runner sources this shell file without set -a, so explicit exports
are necessary for independent cron. Do not rerun the cron installer during
cutover: it overwrites the daily config. Do not change legacy REQUIRE_LINE
or --line-alerts flags: the existing notifier factory routes them. Apply the
same configuration to any separately launched research monitors and manual
order environments. Do not mount restricted AI credentials into Docker.

Verify the trusted files using subshells, without printing their contents
(ALERT_ID is the validated channel ID from step 1):

```sh
(
  unset BTC_NOTIFICATION_CHANNEL BTC_HERMES_ALERT_CHANNEL_ID
  set -a
  source ./.env
  set +a
  python -m app.notifications.cutover --channel-id "$ALERT_ID" --send-test
)
(
  unset BTC_NOTIFICATION_CHANNEL BTC_HERMES_ALERT_CHANNEL_ID
  source "${PHASE562_CONFIG:-$HOME/.config/ai_trading_btc/phase562_daily.env}"
  python -m app.notifications.cutover --channel-id "$ALERT_ID"
)
```

Both must report configuration_ok=true and the first synthetic_delivery=confirmed.
Sourcing files is an operator action; only source trusted local configurations.
The CLI itself never sources or modifies files.

## 3. Reload and verify runtime

Use the existing native btc-stack maintenance procedure at a safe point. A
git pull or editing .env alone does not replace inherited process environments.
After reload:

```sh
(
  set -a
  source ./.env
  set +a
  python -m app.notifications.cutover --channel-id "$ALERT_ID" --runtime
)
```

This verifies the four stack-owned alert producer PID files (Spot auto, Futures
short, Spot monitor, Phase 5.6.2 scheduler), script argument, checkout and
initial /proc environment. Missing or inaccessible process data fails closed.
It is not proof of current in-process state, loaded code, health, absence of
duplicates or independently started producers. Check btc-status, the Runtime
Operations Dashboard and actual process inventory separately. The daily shell
config and any independent producers must also be verified separately.

Acceptance checklist:
- Startup and normal strategy notifications arrive in the intended channel.
- Observe real, naturally occurring open/close and position/PnL alerts when
  available; do not place a trade just to test notification delivery.
- Observe research heartbeat/OOS and any enabled independent monitor alerts.
- Observe operations incident/recovery delivery when naturally available;
  those operations have their own delivery status. Do not trigger failures
  in the trading engine to generate alerts.
- Verify Hermes command replies still work in the separate command channel.
- Verify reconciliation, no duplicate writers, preserved state and no LINE
  calls in known producers. A synthetic success is not complete acceptance.

## 4. Retire LINE only after acceptance

Remove legacy LINE token/target and unused Discord webhook URL from all
trusted environment sources (including inherited shell/service settings)
and reload affected processes at a safe point. Revoke unused credentials in
the provider consoles only after operator confirmation. Before revocation,
rollback remains available by restoring the former mode and credentials in
every producer and reloading safely. After revocation, rollback needs fresh
credentials.

Repeat the step 2 checks and step 3 runtime check, adding --retired to each.
The CLI reports legacy_credentials_present without revealing values if a
legacy credential is still exported. Inspect local configuration and backups
privately too: unexported values and other services are not covered. Never
delete research or position state or deduplication files. Retain legacy code
and schema names for compatibility; retirement is operational, not a schema
migration. No automatic LINE fallback in HERMES_DISCORD mode.

The CLI returns exit 0 only for the requested checks, not a global retirement
certificate. Its output contains fixed issue codes, no token, channel ID,
command line or process environment. The optional test uses the existing
router and trusted bot sender; no AI inference, order, or automatic retries.

### Native Android linker compatibility (5.9.0.5.8.1)

On native Termux the process command line may contain an Android linker
before the Python interpreter, shifting the script argument from index 1
to index 2. The verifier accepts the exact direct Python form or a single
known Android system/APEX linker followed by a Python executable under
the native Termux prefix. It still requires the exact script path,
checkout, stable process start time and matching notification environment.
Unknown wrappers are not accepted; arbitrary script-name searches are
not an identity check.

After updating the checkout, run the same read-only runtime verification.
An old process can now report wrong_notification_mode and
alert_channel_mismatch instead of unexpected_process. This is not a
successful cutover: a safe reload and subsequent verification remain
necessary. If unexpected_process persists, inspect only the launcher and
interpreter identity locally; do not publish raw command lines or
environments. Actual Termux acceptance is required.

### Observed native Termux exec rewriting (5.9.0.5.8.2)

Operator diagnostics showed argv[0] = python, argv[1] =
/data/data/com.termux/files/usr/bin/python, argv[2] = the exact producer
script, and /proc/PID/exe = /data/data/com.termux/files/usr/bin/python3.13
for all four stack producers. This is not the explicit Android linker
form. The verifier now recognizes that exact rewritten argv layout only
when the executable link also identifies a Python binary directly inside
the native Termux bin directory. Missing executable evidence fails closed.
The original direct and Android linker forms remain supported.

The initial process environment still needs the new configuration.
Passing identity verification alone is not acceptance. Check both actual
configuration files in clean notification-variable subshells before safe
reload. A file named .env with trailing whitespace is not the real .env;
do not source or commit it. Keep any necessary credential backups private.
The root ignore rules cover accidental .env variants and state-backup
directories without ignoring the tracked .env.example. These rules do not
remove files or protect already tracked secrets.
