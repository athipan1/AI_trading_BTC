"""Outbound Discord notifications; independent of the Hermes command client."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

import requests

WEBHOOK_ENV = "BTC_DISCORD_ALERT_WEBHOOK_URL"
MODE_ENV = "BTC_NOTIFICATION_CHANNEL"
_WEBHOOK = re.compile(r"https://discord\.com/api/(?:v10/)?webhooks/[0-9]+/[A-Za-z0-9_-]+\Z")


class NotificationDeliveryError(RuntimeError):
    """Delivery was not confirmed; never include credential-bearing URLs."""


class TextNotifier(Protocol):
    def send_text(self, text: str) -> dict[str, Any]: ...


def notification_mode(env: Mapping[str, str] | None = None) -> str:
    """Keep existing installations on LINE until an explicit cutover."""
    values = os.environ if env is None else env
    mode = values.get(MODE_ENV, "LINE").strip().upper()
    if mode not in {"LINE", "DISCORD", "HERMES_DISCORD", "OFF"}:
        raise ValueError("BTC_NOTIFICATION_CHANNEL must be LINE, DISCORD, HERMES_DISCORD or OFF")
    return mode


def notification_payload(text: str) -> dict[str, Any]:
    message = text.strip()
    if not message:
        raise ValueError("Notification must not be empty")
    units = len(message.encode("utf-16-le")) // 2
    if units > 5000:
        raise ValueError("Notification exceeds 5000 UTF-16 units")
    payload: dict[str, Any] = {"allowed_mentions": {"parse": []}}
    if units <= 2000:
        payload["content"] = message
    else:
        # One atomic request, not a series of partially delivered messages.
        payload["embeds"] = [
            {"description": message[start:start + 2000]}
            for start in range(0, len(message), 2000)
        ]
    return payload


class DiscordWebhookNotifier:
    def __init__(self, webhook_url: str, session: requests.Session | None = None) -> None:
        url = webhook_url.strip()
        if not _WEBHOOK.fullmatch(url):
            raise ValueError("A valid Discord notification webhook is required")
        self._url = url
        if session is None:
            session = requests.Session()
            session.trust_env = False
        self._session = session

    def send_text(self, text: str) -> dict[str, Any]:
        payload = notification_payload(text)
        try:
            response = self._session.post(
                self._url,
                params={"wait": "true"},
                json=payload,
                timeout=(3, 5),
                allow_redirects=False,
            )
        except requests.RequestException:
            raise NotificationDeliveryError("Discord notification network failure") from None
        if response.status_code != 200:
            raise NotificationDeliveryError(
                f"Discord notification unconfirmed: HTTP {response.status_code}"
            )
        try:
            data = response.json()
        except ValueError:
            raise NotificationDeliveryError("Discord notification acknowledgement invalid") from None
        if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"].isdigit():
            raise NotificationDeliveryError("Discord notification acknowledgement missing")
        return {"sent": True, "status_code": 200}


def discord_notifier_from_env(
    env: Mapping[str, str] | None = None,
) -> DiscordWebhookNotifier | None:
    """No credential means unavailable, not a successful send."""
    values = os.environ if env is None else env
    if notification_mode(values) != "DISCORD":
        return None
    url = values.get(WEBHOOK_ENV, "").strip()
    return DiscordWebhookNotifier(url) if url else None


def select_notifier(line_factory: Callable[[], TextNotifier | None]) -> TextNotifier | None:
    """Route explicitly; never silently fall back to LINE after cutover."""
    logger = logging.getLogger(__name__)
    try:
        mode = notification_mode()
        if mode == "OFF":
            return None
        if mode == "HERMES_DISCORD":
            from app.notifications.hermes_discord import hermes_notifier_from_env

            notifier = hermes_notifier_from_env()
            if notifier is None:
                logger.error("Hermes notifications unavailable: alert channel not configured")
            return notifier
        if mode == "DISCORD":
            notifier = discord_notifier_from_env()
            if notifier is None:
                logger.error("Discord notifications unavailable: webhook not configured")
            return notifier
    except ValueError:
        logger.error("Notification configuration invalid; no notification sent")
        return None
    return line_factory()
