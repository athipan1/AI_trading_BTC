import json
from unittest.mock import Mock

import httpx
import pytest

from app.integrations.hermes_agent.restricted_config import RestrictedConfig
from app.notifications import hermes_discord as hd
from app.notifications.discord_webhook import NotificationDeliveryError, select_notifier

GUILD = "111111111111111111"
COMMAND = "222222222222222222"
ALERT = "333333333333333333"
USER = "444444444444444444"
BOT = "555555555555555555"
MESSAGE = "666666666666666666"
SECRET = "secret_test_bot_token_123456"
CFG = RestrictedConfig(GUILD, COMMAND, USER, "test/model:free", "secret_llm_key_123456789", SECRET)


def channel() -> dict:
    return {
        "id": ALERT, "guild_id": GUILD, "type": 0,
        "permission_overwrites": [
            {"id": GUILD, "type": 0, "allow": "0", "deny": "1024"},
            {"id": BOT, "type": 1, "allow": "3072", "deny": "65536"},
            {"id": USER, "type": 1, "allow": "1024", "deny": "0"},
        ],
    }


@pytest.fixture
def mocked(monkeypatch: pytest.MonkeyPatch) -> tuple[list, dict, dict]:
    calls = []
    remote_channel = channel()
    ack = {"id": MESSAGE, "channel_id": ALERT, "author": {"id": BOT}}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.host == "discord.com"
        assert request.headers["Authorization"] == "Bot " + SECRET
        assert CFG.openrouter_key not in str(request.headers)
        if request.url.path == "/api/v10/users/@me" and request.method == "GET":
            return httpx.Response(200, json={"id": BOT, "bot": True})
        if request.url.path == f"/api/v10/channels/{ALERT}" and request.method == "GET":
            return httpx.Response(200, json=remote_channel)
        assert request.url.path == f"/api/v10/channels/{ALERT}/messages"
        assert request.method == "POST"
        assert json.loads(request.content)["allowed_mentions"] == {"parse": []}
        assert SECRET not in request.content.decode()
        return httpx.Response(200, json=ack)

    real_client = httpx.Client

    def factory(**kwargs: object) -> httpx.Client:
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(hd.httpx, "Client", factory)
    monkeypatch.setattr(hd, "private_root", lambda: None)
    monkeypatch.setattr(hd, "load_config", lambda root: CFG)
    return calls, remote_channel, ack


def test_send_uses_bot_only_and_ack(mocked: tuple) -> None:
    calls, _, _ = mocked
    assert hd.HermesDiscordNotifier(ALERT).send_text("@everyone test") == {"sent": True, "status_code": 200}
    assert [r.method for r in calls] == ["GET", "GET", "POST"]
    assert b"@everyone test" in calls[-1].content


def test_long_notification_single_post(mocked: tuple) -> None:
    import json

    calls, _, _ = mocked
    message = "ก" * 4500
    hd.HermesDiscordNotifier(ALERT).send_text(message)
    payload = json.loads(calls[-1].content)
    assert "".join(e["description"] for e in payload["embeds"]) == message
    assert sum(r.method == "POST" for r in calls) == 1


@pytest.mark.parametrize("key,value", [
    ("guild_id", "777777777777777777"), ("id", COMMAND), ("type", 2),
    ("permission_overwrites", []), ("permission_overwrites", None),
])
def test_invalid_destination_no_post(mocked: tuple, key: str, value: object) -> None:
    calls, remote, _ = mocked
    remote[key] = value
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert all(r.method == "GET" for r in calls)


@pytest.mark.parametrize("kind,target", [(0, "777777777777777777"), (1, "888888888888888888")])
def test_other_role_or_member_cannot_view(mocked: tuple, kind: int, target: str) -> None:
    calls, remote, _ = mocked
    remote["permission_overwrites"].append({"id": target, "type": kind, "allow": "1024", "deny": "0"})
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert all(r.method == "GET" for r in calls)


def test_no_bot_member_override(mocked: tuple) -> None:
    calls, remote, _ = mocked
    remote["permission_overwrites"].pop(1)
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert all(r.method == "GET" for r in calls)


def test_command_channel_blocked_before_network(mocked: tuple) -> None:
    calls, _, _ = mocked
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(COMMAND).send_text("test")
    assert calls == []


@pytest.mark.parametrize("key,value", [("channel_id", COMMAND), ("id", ""), ("author", {"id": USER})])
def test_bad_ack_no_retry(mocked: tuple, key: str, value: object) -> None:
    calls, _, ack = mocked
    ack[key] = value
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert sum(r.method == "POST" for r in calls) == 1


def test_private_config_failure_no_network(monkeypatch: pytest.MonkeyPatch, mocked: tuple) -> None:
    calls, _, _ = mocked
    monkeypatch.setattr(hd, "load_config", Mock(side_effect=PermissionError(SECRET)))
    with pytest.raises(NotificationDeliveryError) as exc:
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert SECRET not in str(exc.value)
    assert calls == []


@pytest.mark.parametrize("code", [0, 401, 403, 404, 429, 500])
def test_remote_errors_sanitized(monkeypatch: pytest.MonkeyPatch, mocked: tuple, code: int) -> None:
    from app.integrations.hermes_agent.restricted_transport import RemoteError

    request = Mock(side_effect=RemoteError(code))
    monkeypatch.setattr(hd, "json_request", request)
    with pytest.raises(NotificationDeliveryError, match=f"HTTP {code}"):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    request.assert_called_once()


@pytest.mark.parametrize("value", ["", "https://example.org", "123"])
def test_no_line_or_webhook_fallback(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "HERMES_DISCORD")
    monkeypatch.setenv(hd.ALERT_CHANNEL_ENV, value)
    monkeypatch.setenv("BTC_DISCORD_ALERT_WEBHOOK_URL", "https://discord.com/api/webhooks/123/token")
    line = Mock(side_effect=AssertionError("LINE fallback"))
    assert select_notifier(line) is None
    line.assert_not_called()


def test_router_selects_hermes_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BTC_NOTIFICATION_CHANNEL", "HERMES_DISCORD")
    monkeypatch.setenv(hd.ALERT_CHANNEL_ENV, ALERT)
    line = Mock()
    assert isinstance(select_notifier(line), hd.HermesDiscordNotifier)
    line.assert_not_called()


@pytest.mark.parametrize("allow,deny", [
    ("1024", "65536"), ("3072", "0"), ("68608", "65536"), ("3072", "67584"),
])
def test_bot_requires_send_and_explicit_history_deny(mocked: tuple, allow: str, deny: str) -> None:
    calls, remote, _ = mocked
    remote["permission_overwrites"][1].update(allow=allow, deny=deny)
    with pytest.raises(NotificationDeliveryError):
        hd.HermesDiscordNotifier(ALERT).send_text("test")
    assert all(r.method == "GET" for r in calls)


def test_command_allowlist_unchanged() -> None:
    from app.integrations.hermes_agent.restricted_client import COMMANDS

    assert COMMANDS == frozenset({
        "!btc help", "!btc status", "!btc analyze", "!btc memory", "!btc propose", "!btc models",
    })
