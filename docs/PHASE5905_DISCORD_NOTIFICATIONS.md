# Phase 5.9.0.5 — Discord notification migration

Depends on PR #131 acceptance before runtime deployment. This initial adapter is outbound-only and does not use the Hermes bot token or LLM. No notification is sent just by importing it.

## Cutover design
- Use a dedicated Discord webhook in a private, operator-only channel, separate from the restricted research/AI command channel. Trading notifications contain account and order details. Never send the webhook URL to chat, logs, Git, or an LLM.
- Keep LINE working until real Discord delivery is confirmed. Existing installations remain on LINE during migration. Explicit target configuration: BTC_NOTIFICATION_CHANNEL=DISCORD and BTC_DISCORD_ALERT_WEBHOOK_URL (local secret).
- Wire the adapter into Spot/Futures startup, order and signal notifications, Position Monitor, manual order notifications, Phase 5.6.6 OOS, 5.7.4 Candidate V2, 5.7.7 Portfolio Monitor, 5.7.8 Portfolio Gate, and scheduler/Compose configuration. Preserve the legacy alert flags, result fields, evidence and deduplication files during transition.
- Notification network failure must not change execution/risk rules or mark unsent notifications as delivered. Never retry an ambiguous POST automatically. Require confirmed delivery before advancing alert state. A lost response may still result in duplicate delivery on a later scheduled attempt.
- Test missing credentials, invalid URLs, webhook rate limits, timeout, no duplicate processes and no LINE calls in Discord mode. Exercise a synthetic alert before any trading or research data is sent.
- Only remove/revoke LINE credentials after all callers work in Discord mode and actual Termux/Discord acceptance is complete. No OOS reset and no change to FREE_ONLY/ZDR.

Phase 5.9.0.5 provides the legacy webhook route. For the optional unified Hermes bot route, see [Phase 5.9.0.5.1](PHASE59051_HERMES_NOTIFICATIONS.md). Do not cut over until the chosen route passes local acceptance.

The legacy CLI flag --line-alerts still enables research notifications; the selected channel is determined by BTC_NOTIFICATION_CHANNEL. Legacy state filenames and line_notification result fields are retained for compatibility. In OFF or missing Discord configuration, pending Position Monitor delivery records remain unacknowledged. The daily research scheduler sources its own phase562_daily.env; configure the same mode and webhook there and in the environment of any independent research monitor. Do not deploy a mixed-channel configuration.

For the first synthetic notification test, create a dedicated private Discord webhook and use the existing local secret-management procedure. Do not paste the webhook in a shell command or commit it. Test with a non-sensitive text message only before enabling actual delivery.

The outbound webhook is synchronous with bounded connection/read timeouts; this is not a durable asynchronous outbox. A Discord outage can delay a notification caller, and ambiguous sends may be duplicated on later attempts. Existing trading risk rules and OOS evidence remain unchanged.
