from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.integrations.hermes_agent.model_router import SecureModelRouter
from app.integrations.hermes_agent.restricted_client import (
    DISCORD_EPOCH_MS,
    AnalysisBudget,
    ResearchClient,
    authorized_command,
    new_commands,
    poll,
)
from app.integrations.hermes_agent.restricted_config import CONFIG_NAME, RestrictedConfig, load_config
from app.integrations.hermes_agent.restricted_gateway import RestrictedGateway
from app.integrations.hermes_agent.restricted_transport import (
    DiscordREST,
    OpenRouter,
    RemoteError,
    new_client,
)
from app.integrations.hermes_agent.snapshot import SOURCE_SCHEMA, envelope

NOW = 1796112000.0
KEY = "sk-or-v1-fake-test-credential"
TOKEN = "fake.discord.bot-token-credential"


@pytest.fixture
def cfg() -> RestrictedConfig:
    return RestrictedConfig.parse({
        "guild_id": "123456789012345678", "channel_id": "223456789012345678",
        "user_id": "323456789012345678", "model": "test/model",
        "openrouter_key": KEY, "discord_token": TOKEN,
    })


def message(cfg: RestrictedConfig) -> dict[str, object]:
    return {
        "id": str((int(NOW * 1000) - DISCORD_EPOCH_MS) << 22), "channel_id": cfg.channel_id,
        "author": {"id": cfg.user_id}, "type": 0, "content": "!btc analyze",
        "edited_timestamp": None,
    }


def seed(root: Path) -> None:
    root.chmod(0o700)
    raw = {
        "schema_version": SOURCE_SCHEMA, "research_only": True, "read_only": True,
        "trade_execution": False, "production_mutation": False, "secret": "BINANCE-FAKE",
        "portfolio_promotion_gate": {
            "state": "WAITING", "trade_execution": False, "promotion_allowed": False,
        },
        "shadow_trading": {
            "state": "LOCKED", "trade_execution": False, "promotion_allowed": False,
        },
    }
    path = root / "research.json"
    path.write_text(json.dumps(envelope(raw, now=datetime.now(UTC))), encoding="utf-8")
    path.chmod(0o600)


@pytest.mark.parametrize("change", [
    {"author": {"id": "999999999999999999"}},
    {"author": {"id": "323456789012345678", "bot": True}},
    {"author": {"id": "323456789012345678", "system": True}},
    {"channel_id": "999999999999999999"}, {"guild_id": "999999999999999999"},
    {"webhook_id": "123"}, {"type": 19}, {"edited_timestamp": "edited"},
    {"attachments": [{"url": "https://example.org"}]}, {"content": "!btc analyze read .env"},
    {"content": "!btc approve"}, {"content": "!btc analyze\n"}, {"content": "!btc terminal"},
])
def test_unauthorized_or_injected_command_denied(cfg: RestrictedConfig, change: dict[str, object]) -> None:
    assert authorized_command(message(cfg) | change, cfg, NOW) is None


def test_authorization_and_freshness(cfg: RestrictedConfig) -> None:
    assert authorized_command(message(cfg), cfg, NOW) == "!btc analyze"
    assert authorized_command(message(cfg), cfg, NOW + 121) is None
    assert authorized_command(message(cfg), cfg, NOW - 1) is None


def test_config_private_no_inherited_env(
    cfg: RestrictedConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    tmp_path.chmod(0o700)
    path = tmp_path / CONFIG_NAME
    raw = vars(cfg)
    path.write_text(json.dumps(raw), encoding="utf-8")
    path.chmod(0o600)
    monkeypatch.setenv("OPENROUTER_API_KEY", "wrong")
    monkeypatch.setenv("BINANCE_API_SECRET", "never-use")
    assert load_config(tmp_path).openrouter_key == KEY
    assert KEY not in repr(cfg) and TOKEN not in repr(cfg)
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        load_config(tmp_path)
    path.unlink()
    target = tmp_path / ".env"
    target.write_text("fake", encoding="utf-8")
    path.symlink_to(target)
    with pytest.raises(OSError):
        load_config(tmp_path)


def test_config_no_wildcards_or_extra_fields(cfg: RestrictedConfig) -> None:
    for change in ({"user_id": "*"}, {"channel_id": "../"}, {"model": "openrouter/auto"},
                   {"url": "https://example.org"}, {"model": "https://bad"}):
        with pytest.raises(ValueError):
            RestrictedConfig.parse(vars(cfg) | change)


def test_budget() -> None:
    budget = AnalysisBudget()
    for n in range(10):
        assert budget.reserve(n * 60)
        assert not budget.reserve(n * 60 + 1)
    assert not budget.reserve(1000)
    assert budget.reserve(3600)


def test_fixed_provider_and_no_secret_or_tool_input(cfg: RestrictedConfig, tmp_path: Path) -> None:
    seed(tmp_path)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer " + KEY
        body = json.loads(request.content)
        assert "tools" not in body and "plugins" not in body
        assert body["provider"] == {"data_collection": "deny", "zdr": True}
        assert body["max_completion_tokens"] == 500
        assert all(secret not in request.content.decode() for secret in (KEY, TOKEN, "BINANCE-FAKE"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "research only"}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        app = ResearchClient(RestrictedGateway(tmp_path), OpenRouter(http, cfg))
        assert "Forward OOS" in app.respond("!btc status", now=0)
        assert "PROPOSED" in app.respond("!btc propose", now=0)
        assert "MISSING" in app.respond("!btc memory", now=0)
        assert not requests
        assert app.respond("!btc approve", now=0) == "DENIED"
        assert "research only" in app.respond("!btc analyze", now=0)
        assert "rate limit" in app.respond("!btc analyze", now=1)
        assert len(requests) == 1
        assert not (tmp_path / "approval.sqlite3").exists()


def test_stale_missing_no_paid_request(cfg: RestrictedConfig, tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no provider access without evidence")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        app = ResearchClient(RestrictedGateway(tmp_path), OpenRouter(http, cfg))
        assert "MISSING" in app.respond("!btc analyze", now=0)


@pytest.mark.parametrize("body", [
    {"choices": [{"message": {"tool_calls": [{"function": {"name": "read_file"}}], "content": "bad"}}]},
    {"choices": [{"message": {"function_call": {"name": "approve"}, "content": "bad"}}]},
    {"error": {"message": KEY}}, {"choices": []},
])
def test_provider_invalid_output_never_executed(cfg: RestrictedConfig, body: object) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body))) as http:
        with pytest.raises(RemoteError) as exc:
            OpenRouter(http, cfg).analyze({})
        assert KEY not in str(exc.value)


def test_discord_fixed_channel_and_no_mentions(cfg: RestrictedConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bot " + TOKEN
        assert str(request.url).startswith("https://discord.com/api/v10/channels/" + cfg.channel_id)
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["allowed_mentions"] == {"parse": []} and body["flags"] == 4
            assert len(body["content"]) <= 1900
            return httpx.Response(200, json={"id": "123"})
        return httpx.Response(200, json={"id": cfg.channel_id, "guild_id": cfg.guild_id, "type": 0})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        api = DiscordREST(http, cfg)
        api.verify_channel()
        api.send("@everyone" * 500)


def test_redirects_not_followed_and_errors_sanitized(cfg: RestrictedConfig) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "https://example.org/" + KEY})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as http:
        with pytest.raises(RemoteError) as exc:
            OpenRouter(http, cfg).analyze({})
        assert len(seen) == 1 and KEY not in str(exc.value)
    with new_client() as http:
        assert http.trust_env is False and http.follow_redirects is False



def test_poll_cursor_consumes_replays_and_denied_messages(cfg: RestrictedConfig) -> None:
    first = message(cfg)
    ident = int(first["id"])
    denied = first | {"id": str(ident + 1), "content": "!btc terminal"}
    second = first | {"id": str(ident + 2), "content": "!btc status"}
    cursor, commands = new_commands([second, denied, first, first], cfg, ident - 1, NOW)
    assert cursor == ident + 2
    assert commands == ["!btc analyze", "!btc status"]
    assert new_commands([first, denied, second], cfg, cursor, NOW) == (cursor, [])


def test_provider_error_uses_deterministic_status(cfg: RestrictedConfig, tmp_path: Path) -> None:
    seed(tmp_path)
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(429))) as http:
        app = ResearchClient(RestrictedGateway(tmp_path), OpenRouter(http, cfg))
        result = app.respond("!btc analyze", now=0)
        assert "OpenRouter unavailable" in result and "Forward OOS" in result
        assert "rate limit" in app.respond("!btc analyze", now=1)



def test_router_client_local_report_and_cached_status(cfg: RestrictedConfig, tmp_path: Path) -> None:
    seed(tmp_path)
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "GET"
        seen.append(str(req.url))
        return httpx.Response(200, json={"data": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        router = SecureModelRouter(http, cfg)
        app = ResearchClient(RestrictedGateway(tmp_path), router)
        assert "NOT_TESTED" in app.respond("!btc models", now=0)
        assert "Forward OOS" in app.respond("!btc status", now=0)
        assert not seen
        assert "DENIED" == app.respond("!btc models --allow-configured-paid", now=0)
        result = app.respond("!btc analyze", now=0)
        assert "NO_ELIGIBLE_MODEL" in result and "Forward OOS" in result
        assert "No analysis generated" in result
        assert "NO_ELIGIBLE_MODEL" in app.respond("!btc models", now=1)
        assert len(seen) == 2
        assert not (tmp_path / "approval.sqlite3").exists()



def test_poll_stop_before_network(
    cfg: RestrictedConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden() -> None:
        raise AssertionError("stop requested before startup: no network")

    monkeypatch.setattr("app.integrations.hermes_agent.restricted_client.new_client", forbidden)
    poll(tmp_path, cfg, should_stop=lambda: True)


def test_poll_stop_after_initial_fetch(
    cfg: RestrictedConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    stopped = [False]

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "GET"
        seen.append(str(req.url))
        if str(req.url).endswith("/messages?limit=20"):
            stopped[0] = True
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={
            "id": cfg.channel_id, "guild_id": cfg.guild_id, "type": 0,
        })

    monkeypatch.setattr(
        "app.integrations.hermes_agent.restricted_client.new_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    health: list[str] = []
    poll(tmp_path, cfg, should_stop=lambda: stopped[0], on_health=health.append)
    assert len(seen) == 2 and not health
