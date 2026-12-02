"""Trusted outbound-only notifications under the existing restricted Discord bot identity."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Mapping
from typing import Any

import httpx

from app.integrations.hermes_agent.restricted_config import ID, load_config
from app.integrations.hermes_agent.restricted_transport import DISCORD_URL, RemoteError, json_request
from app.integrations.hermes_agent.secure_policy import private_root
from app.notifications.discord_webhook import (
    NotificationDeliveryError,
    notification_mode,
    notification_payload,
)

ALERT_CHANNEL_ENV = "BTC_HERMES_ALERT_CHANNEL_ID"
VIEW_CHANNEL = 1 << 10
SEND_MESSAGES = 1 << 11
READ_MESSAGE_HISTORY = 1 << 16
MAX_OVERWRITES = 1000


def _private_overwrites(channel: dict[str, Any], guild: str, user: str, bot: str) -> bool:
    """Conservative explicit channel ACL check; admins/owner bypass Discord overwrites."""
    rows = channel.get("permission_overwrites")
    if not isinstance(rows, list) or len(rows) > MAX_OVERWRITES:
        return False
    everyone_denied = False
    bot_allowed = False
    seen: set[str] = set()
    for row in rows:
        if type(row) is not dict:
            return False
        target, kind = row.get("id"), row.get("type")
        allow, deny = row.get("allow"), row.get("deny")
        if (
            type(target) is not str or not ID.fullmatch(target) or target in seen
            or type(kind) is not int or kind not in (0, 1)
            or type(allow) is not str or type(deny) is not str
            or not allow.isascii() or not deny.isascii()
            or not allow.isdigit() or not deny.isdigit() or max(len(allow), len(deny)) > 32
        ):
            return False
        seen.add(target)
        a, d = int(allow), int(deny)
        if a & d & VIEW_CHANNEL:
            return False
        if target == guild and kind == 0:
            everyone_denied = bool(d & VIEW_CHANNEL) and not bool(a & VIEW_CHANNEL)
        if a & VIEW_CHANNEL:
            if kind != 1 or target not in {user, bot}:
                return False
            if target == bot:
                bot_allowed = bool(a & SEND_MESSAGES) and bool(d & READ_MESSAGE_HISTORY)
                if a & READ_MESSAGE_HISTORY or d & SEND_MESSAGES:
                    return False
    return everyone_denied and bot_allowed


class HermesDiscordNotifier:
    """Reuse only the bot identity in trusted host code, not in a model/tool context."""

    def __init__(self, channel_id: str) -> None:
        if not ID.fullmatch(channel_id):
            raise ValueError("explicit Hermes alert channel ID required")
        self._channel_id = channel_id

    def send_text(self, text: str) -> dict[str, Any]:
        payload = notification_payload(text)
        if "content" in payload:
            payload["flags"] = 4  # Suppress automatic link embeds for plain text.
        try:
            # No token in env, argv, persistent notifier state, or separate secret copy.
            # The existing private config reader validates owner, mode, links and schema.
            cfg = load_config(private_root())
            if self._channel_id == cfg.channel_id:
                raise NotificationDeliveryError("alert and AI command channels must differ")
            guild_id, user_id = cfg.guild_id, cfg.user_id
            authorization = "Bot " + cfg.discord_token
            del cfg
            url = f"{DISCORD_URL}/channels/{self._channel_id}"
            with httpx.Client(
                timeout=httpx.Timeout(5, connect=3), trust_env=False, follow_redirects=False,
            ) as client:
                identity = json_request(client, "GET", DISCORD_URL + "/users/@me", authorization)
                if (
                    type(identity) is not dict or identity.get("bot") is not True
                    or type(identity.get("id")) is not str or not ID.fullmatch(identity["id"])
                ):
                    raise NotificationDeliveryError("Discord bot identity not verified")
                channel = json_request(client, "GET", url, authorization)
                if (
                    type(channel) is not dict or channel.get("id") != self._channel_id
                    or channel.get("guild_id") != guild_id
                    or type(channel.get("type")) is not int or channel["type"] != 0
                    or not _private_overwrites(channel, guild_id, user_id, identity["id"])
                ):
                    raise NotificationDeliveryError("private Discord alert channel not verified")
                result = json_request(client, "POST", url + "/messages", authorization, payload=payload)
                if (
                    type(result) is not dict or type(result.get("id")) is not str
                    or not ID.fullmatch(result["id"]) or result.get("channel_id") != self._channel_id
                    or type(result.get("author")) is not dict
                    or result["author"].get("id") != identity["id"]
                ):
                    raise NotificationDeliveryError("Discord alert acknowledgement invalid")
        except RemoteError as exc:
            raise NotificationDeliveryError(f"Hermes alert unconfirmed: HTTP {exc.code}") from None
        except (OSError, ValueError, httpx.HTTPError, NotImplementedError, RecursionError):
            raise NotificationDeliveryError("Hermes alert unavailable") from None
        return {"sent": True, "status_code": 200}


def hermes_notifier_from_env(
    env: Mapping[str, str] | None = None,
) -> HermesDiscordNotifier | None:
    values = os.environ if env is None else env
    if notification_mode(values) != "HERMES_DISCORD":
        return None
    channel_id = values.get(ALERT_CHANNEL_ENV, "").strip()
    return HermesDiscordNotifier(channel_id) if channel_id else None


def main() -> int:
    parser = argparse.ArgumentParser(description="Send a synthetic Hermes notification; no config writes")
    parser.add_argument("--test-channel", required=True, help="Private alert text channel ID")
    args = parser.parse_args()
    # Avoid low-level network diagnostics in the standalone operator test.
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        result = HermesDiscordNotifier(args.test_channel).send_text(
            "[TEST] AI Trading BTC | Phase 5.9.0.5.1 | Hermes notification acceptance"
        )
        print(result)
        return 0
    except (NotificationDeliveryError, ValueError) as exc:
        # All delivery errors above have fixed or sanitized messages.
        print(f"FAILED: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
