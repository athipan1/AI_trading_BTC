from __future__ import annotations

import json

import httpx
import pytest

from app.integrations.hermes_agent.model_router import (
    CATALOG_URL,
    FREE_CAP,
    PAID_CAP,
    ZDR_URL,
    SecureModelRouter,
    price_ok,
    select_models,
)
from app.integrations.hermes_agent.restricted_config import RestrictedConfig
from app.integrations.hermes_agent.restricted_transport import OPENROUTER_URL, RemoteError

A = "test/a:free"
B = "test/b:free"
PAID = "openai/gpt-4.1-mini"
PRICE = {"prompt": "0", "completion": "0", "request": "0"}
PAID_PRICE = {"prompt": "0.0000004", "completion": "0.0000016", "request": "0"}
KEY = "sk-or-v1-fake-test-credential"
TOKEN = "fake.discord.bot-token-credential"


def config(model: str = A) -> RestrictedConfig:
    return RestrictedConfig.parse({
        "guild_id": "123456789012345678", "channel_id": "223456789012345678",
        "user_id": "323456789012345678", "model": model,
        "openrouter_key": KEY, "discord_token": TOKEN,
    })


def model_row(model: str, price: dict[str, str] = PRICE) -> dict[str, object]:
    return {
        "id": model, "pricing": price, "supported_parameters": ["max_tokens"],
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "endpoints": ["/api/v1/chat/completions"],
    }


def endpoint(model: str, price: dict[str, str] = PRICE) -> dict[str, object]:
    return {"model_id": model, "pricing": price, "supported_parameters": ["max_tokens"]}


def data(*rows: dict[str, object]) -> dict[str, object]:
    return {"data": list(rows)}


@pytest.mark.parametrize("price", [
    {}, {"prompt": "0"}, {"prompt": "NaN", "completion": "0"},
    {"prompt": "0", "completion": "Infinity"}, {"prompt": "0", "completion": "-1"},
    {"prompt": "0", "completion": "0", "request": "0.01"},
    {"prompt": "0", "completion": "0", "unknown_charge": "0.01"},
    {"prompt": False, "completion": "0"},
])
def test_unknown_or_nonzero_free_price_rejected(price: object) -> None:
    assert not price_ok(price, paid=False)


def test_catalog_intersection_rejects_specialized_paid_and_non_zdr() -> None:
    decider = "perplexity/pplx-decider-v1.3:free"
    tool = "scaledown/toolcall:free"
    not_text = model_row("test/decision:free")
    not_text["architecture"] = {"input_modalities": ["text"], "output_modalities": ["decisions"]}
    wrong_api = model_row("test/wrong-api:free") | {"endpoints": ["/api/alpha/decisions"]}
    no_cap = model_row("test/no-cap:free") | {"supported_parameters": []}
    catalog = data(model_row(A), model_row(B), model_row(PAID, PAID_PRICE),
                   model_row(decider), model_row(tool), not_text, wrong_api, no_cap)
    zdr = data(endpoint(B), endpoint(PAID, PAID_PRICE), endpoint(decider), endpoint(tool),
               endpoint("test/decision:free"), endpoint("test/wrong-api:free"),
               endpoint("test/no-cap:free"), endpoint("test/unlisted:free"))
    assert select_models(catalog, zdr, A) == (B,)
    assert select_models(catalog, zdr, PAID, allow_paid=True) == (B, PAID)
    assert select_models(catalog, zdr, A, allow_paid=True) == (B,)


def test_paid_caps_and_exact_model() -> None:
    assert price_ok(PAID_PRICE, paid=True)
    assert not price_ok({"prompt": "0.000002", "completion": "0"}, paid=True)
    assert not price_ok({"prompt": "0", "completion": "0.000006"}, paid=True)
    assert not price_ok({"prompt": "0", "completion": "0", "request": "1"}, paid=True)
    assert select_models(data(model_row(PAID, PAID_PRICE)),
                         data(endpoint(PAID, PAID_PRICE)), PAID) == ()


def test_fallback_after_404_and_cached_cooldown() -> None:
    sent: list[str] = []
    discovery: list[str] = []
    now = [100.0]

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer " + KEY
        if req.method == "GET":
            discovery.append(str(req.url))
            assert not req.content
            payload = data(model_row(A), model_row(B)) if str(req.url) == CATALOG_URL else (
                data(endpoint(A), endpoint(B))
            )
            assert str(req.url) in (CATALOG_URL, ZDR_URL)
            return httpx.Response(200, json=payload)
        assert str(req.url) == OPENROUTER_URL
        body = json.loads(req.content)
        sent.append(body["model"])
        assert body["provider"] == {
            "data_collection": "deny", "zdr": True, "max_price": FREE_CAP,
            "require_parameters": True, "allow_fallbacks": False,
        }
        assert body["max_tokens"] == 500 and "tools" not in body and "plugins" not in body
        assert KEY not in req.content.decode() and TOKEN not in req.content.decode()
        if body["model"] == A:
            return httpx.Response(404)
        return httpx.Response(200, json={"choices": [{"message": {"content": "advisory"}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        router = SecureModelRouter(http, config(), clock=lambda: now[0])
        assert router.analyze({"test": True}) == "advisory"
        assert sent == [A, B]
        assert router.last_model == B
        now[0] += 60
        assert router.analyze({"test": True}) == "advisory"
        assert sent == [A, B, B] and len(discovery) == 2
        assert router.describe()["state"] == "AVAILABLE"


@pytest.mark.parametrize("code", [400, 401, 402, 403, 429, 503])
def test_non_404_no_fallback(code: int) -> None:
    sent: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=(
                data(model_row(A), model_row(B)) if str(req.url) == CATALOG_URL
                else data(endpoint(A), endpoint(B))
            ))
        sent.append(json.loads(req.content)["model"])
        return httpx.Response(code)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        router = SecureModelRouter(http, config())
        with pytest.raises(RemoteError):
            router.analyze({})
        with pytest.raises(RemoteError):
            router.analyze({})
        assert sent == [A]


def test_no_model_and_discovery_failure_no_completion() -> None:
    now = [0.0]
    requests: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "GET"
        requests.append(str(req.url))
        if now[0] > 300:
            return httpx.Response(503)
        return httpx.Response(200, json=data())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        router = SecureModelRouter(http, config(), clock=lambda: now[0])
        with pytest.raises(RemoteError):
            router.analyze({})
        assert router.state == "NO_ELIGIBLE_MODEL"
        now[0] = 301
        with pytest.raises(RemoteError):
            router.analyze({})
        assert router.state == "DISCOVERY_FAILED"
        with pytest.raises(RemoteError):
            router.analyze({})
        assert len(requests) == 3


def test_paid_opt_in_and_request_cap() -> None:
    sent: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=(
                data(model_row(PAID, PAID_PRICE)) if str(req.url) == CATALOG_URL
                else data(endpoint(PAID, PAID_PRICE))
            ))
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "advisory"}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(RemoteError):
            SecureModelRouter(http, config(PAID)).analyze({})
        assert not sent
        router = SecureModelRouter(http, config(PAID), allow_paid=True)
        assert router.analyze({}) == "advisory"
        assert sent[0]["model"] == PAID and sent[0]["provider"]["max_price"] == PAID_CAP


def test_attempt_and_hourly_request_budget() -> None:
    now = [0.0]
    sent: list[str] = []
    models = [A, B, "test/c:free"]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            rows = [model_row(m) for m in models] if str(req.url) == CATALOG_URL else (
                [endpoint(m) for m in models]
            )
            return httpx.Response(200, json=data(*rows))
        sent.append(json.loads(req.content)["model"])
        return httpx.Response(404 if now[0] == 0 else 200, json={
            "choices": [{"message": {"content": "advisory"}}],
        })

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        router = SecureModelRouter(http, config(), clock=lambda: now[0])
        with pytest.raises(RemoteError):
            router.analyze({})
        assert sent == [A, B]
        for i in range(1, 9):
            now[0] = i * 60.0
            assert router.analyze({}) == "advisory"
        now[0] = 540
        with pytest.raises(RemoteError):
            router.analyze({})
        assert len(sent) == 10 and router.state == "REQUEST_BUDGET_EXHAUSTED"
