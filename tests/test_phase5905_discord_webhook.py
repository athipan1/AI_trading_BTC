from unittest.mock import Mock

import pytest
import requests

from app.notifications.discord_webhook import (
    DiscordWebhookNotifier,
    NotificationDeliveryError,
    discord_notifier_from_env,
    notification_mode,
    select_notifier,
)

URL = "https://discord.com/api/webhooks/123/test_token"


def test_legacy_default_and_opt_in() -> None:
    assert notification_mode({}) == "LINE"
    assert discord_notifier_from_env({"BTC_DISCORD_ALERT_WEBHOOK_URL": URL}) is None
    assert discord_notifier_from_env({"BTC_NOTIFICATION_CHANNEL": "OFF"}) is None
    assert discord_notifier_from_env({"BTC_NOTIFICATION_CHANNEL": "DISCORD"}) is None
    assert discord_notifier_from_env({
        "BTC_NOTIFICATION_CHANNEL": "discord", "BTC_DISCORD_ALERT_WEBHOOK_URL": URL,
    }) is not None
    with pytest.raises(ValueError):
        notification_mode({"BTC_NOTIFICATION_CHANNEL": "invalid"})


@pytest.mark.parametrize("url", [
    "http://discord.com/api/webhooks/123/token",
    "https://discord.com.evil.test/api/webhooks/123/token",
    URL + "?wait=false",
    URL + "/extra",
])
def test_reject_untrusted_webhook(url: str) -> None:
    with pytest.raises(ValueError):
        DiscordWebhookNotifier(url)


def test_send_requires_ack_and_suppresses_mentions() -> None:
    session = Mock(spec=requests.Session)
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {"id": "1234"}
    notifier = DiscordWebhookNotifier(URL, session)
    assert notifier.send_text("@everyone test") == {"sent": True, "status_code": 200}
    session.post.assert_called_once_with(
        URL, params={"wait": "true"},
        json={"allowed_mentions": {"parse": []}, "content": "@everyone test"},
        timeout=(3, 5), allow_redirects=False,
    )


def test_long_message_is_one_request() -> None:
    session = Mock(spec=requests.Session)
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {"id": "123"}
    text = "ก" * 4500
    DiscordWebhookNotifier(URL, session).send_text(text)
    payload = session.post.call_args.kwargs["json"]
    assert "".join(item["description"] for item in payload["embeds"]) == text
    assert session.post.call_count == 1


@pytest.mark.parametrize("status", [204, 302, 401, 429, 500])
def test_unconfirmed_status_is_not_success(status: int) -> None:
    session = Mock(spec=requests.Session)
    session.post.return_value.status_code = status
    with pytest.raises(NotificationDeliveryError, match=str(status)):
        DiscordWebhookNotifier(URL, session).send_text("test")


def test_missing_ack_and_secret_free_error() -> None:
    session = Mock(spec=requests.Session)
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {}
    notifier = DiscordWebhookNotifier(URL, session)
    with pytest.raises(NotificationDeliveryError):
        notifier.send_text("test")
    session.post.side_effect = requests.ConnectionError(URL)
    with pytest.raises(NotificationDeliveryError) as exc:
        notifier.send_text("test")
    assert URL not in str(exc.value)


@pytest.mark.parametrize("mode", ["DISCORD", "OFF", "invalid"])
def test_new_modes_never_invoke_line(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", mode)
    monkeypatch.delenv("BTC_DISCORD_ALERT_WEBHOOK_URL", raising=False)
    factory = Mock(side_effect=AssertionError("LINE must not be called"))
    assert select_notifier(factory) is None
    factory.assert_not_called()


def test_discord_route_ignores_line_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "DISCORD")
    monkeypatch.setenv("BTC_DISCORD_ALERT_WEBHOOK_URL", URL)
    factory = Mock(side_effect=AssertionError("LINE must not be called"))
    assert isinstance(select_notifier(factory), DiscordWebhookNotifier)
    factory.assert_not_called()


def test_legacy_route_preserves_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BTC_NOTIFICATION_CHANNEL", raising=False)
    factory = Mock()
    assert select_notifier(factory) is factory.return_value
    factory.assert_called_once_with()
