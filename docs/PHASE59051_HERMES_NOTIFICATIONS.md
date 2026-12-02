# Phase 5.9.0.5.1 — Unified Hermes Discord Notification

Native Termux trusted-host integration. The same Discord bot identity sends
notifications and handles restricted research commands. Notification delivery
uses the existing TextNotifier contract and does not call the model, gateway,
approval workflow or managed client process. No changes to trade execution,
risk rules, evidence, FREE_ONLY, ZDR or full-agent restrictions.

## Prepare a separate private channel
Create a normal text channel, btc-trading-alerts, in the same guild as the
existing Hermes command channel. In channel-specific permissions:
- @everyone: explicitly deny View Channel.
- Add Hermes-trading as an individual member override (not its role):
  allow View Channel and Send Messages; deny Read Message History.
- Add the configured operator as an individual member if needed.
- No other member or role may explicitly allow View Channel.
- Do not grant the bot Administrator, Manage Channels or Manage Webhooks.
  Review guild ownership, administrator roles and bot roles: Discord admins
  bypass channel overwrites. The runtime check is conservative, not a full
  effective-permissions audit. The same bot identity is NOT a separate
  Discord security principal or OS sandbox. Do not add other users/admins
  without reviewing alert confidentiality.

Enable Developer Mode in Discord, copy the new channel ID (not guild ID or
the command channel ID). Do not paste tokens into commands or Git.

## Synthetic test before any configuration changes
After CI and merge, update the checkout and run:
```sh
python -m pytest tests/test_phase59051_hermes_discord.py tests/test_phase5905_discord_webhook.py -rs
python -m app.notifications.hermes_discord --test-channel YOUR_ALERT_CHANNEL_ID
```
Expect {'sent': True, 'status_code': 200} and a message from Hermes-trading
in the new channel. No OpenRouter request, no order and no configuration
write. Do not enable real alerts until this succeeds.

## Explicit cutover after acceptance
Set BTC_NOTIFICATION_CHANNEL=HERMES_DISCORD and
BTC_HERMES_ALERT_CHANNEL_ID=<the validated channel ID> in the trusted local
.env, phase562_daily.env (export the variables), and environments of any
independent research monitors. No Bot Token or OpenRouter key in these
files. The existing private restricted-ai.json is read by trusted host
notification code; its reader loads the full config transiently and the
notification code retains only the bot authorization for the HTTPS calls.
There is no new secret file or credential copy. This does not isolate
same-UID host code from other host code; the model gets neither credential
nor notification content.

Existing long-lived producers require a planned reload/restart to pick up
the new mode and Python code. Do not restart trading with open unprotected
positions or unresolved order attempts. Verify reconciliation and no
duplicate services first. Do not reset state, OOS or alert dedup files.
Retain LINE and webhook credentials during acceptance. Verify startup,
ongoing strategy and research alerts, command replies, and no LINE calls.
Only after all producers are verified, revoke unused LINE and webhook
credentials. Roll back to LINE by restoring the old mode in every producer
and reloading at a safe point. OFF explicitly disables notifications.
No automatic fallback to LINE or webhook in HERMES_DISCORD mode.

Each send checks bot identity, guild, channel type and explicit private
overwrites (including explicit bot Send Messages allow and Read Message
History deny) before posting, suppresses mentions, and requires a matching
message acknowledgement. ACL changes between verification and posting
cannot be made atomic. A synchronous send can delay a producer on network
failure; no automatic retries or durable outbox. Existing later scheduled
attempts may duplicate ambiguous delivery. No new independent alert or PnL
events are introduced; this reuses the existing producers and formatters.
Docker deployments are not enabled by this change (private config is not
mounted); do not mount the full AI credential directory into containers
just to enable notifications. Use a separately designed boundary there.
