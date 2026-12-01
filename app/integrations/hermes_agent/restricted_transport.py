"""Fixed outbound HTTPS APIs. No arbitrary destinations or inherited proxy settings."""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.integrations.hermes_agent.restricted_config import RestrictedConfig

MAX_RESPONSE = 1_000_000
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DISCORD_URL = "https://discord.com/api/v10"


class RemoteError(RuntimeError):
    """Sanitized API failure; never include response bodies, headers or tokens."""

    def __init__(self, code: int = 0) -> None:
        super().__init__("remote service unavailable")
        self.code = code


def new_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(20, connect=5), trust_env=False, follow_redirects=False)


def json_request(
    client: httpx.Client, method: str, url: str, authorization: str,
    *, payload: dict[str, object] | None = None, max_bytes: int = MAX_RESPONSE,
) -> Any:
    try:
        with client.stream(
            method, url, headers={
                "Authorization": authorization, "Accept": "application/json", "Accept-Encoding": "identity",
            },
            json=payload,
        ) as response:
            if response.status_code != 200:
                raise RemoteError(response.status_code)
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise RemoteError()
            raw = bytearray()
            for chunk in response.iter_bytes(chunk_size=8192):
                raw.extend(chunk)
                if len(raw) > max_bytes:
                    raise RemoteError()
            return json.loads(raw)
    except (httpx.HTTPError, ValueError, RecursionError):
        raise RemoteError() from None


class DiscordREST:
    def __init__(self, client: httpx.Client, config: RestrictedConfig) -> None:
        self.client = client
        self.config = config
        self._channel = f"{DISCORD_URL}/channels/{config.channel_id}"

    def verify_channel(self) -> None:
        channel = json_request(self.client, "GET", self._channel, "Bot " + self.config.discord_token)
        if (
            not isinstance(channel, dict) or channel.get("id") != self.config.channel_id
            or channel.get("guild_id") != self.config.guild_id or channel.get("type") != 0
        ):
            raise RemoteError()

    def recent(self) -> list[dict[str, object]]:
        result = json_request(
            self.client, "GET", self._channel + "/messages?limit=20", "Bot " + self.config.discord_token,
        )
        if not isinstance(result, list) or len(result) > 20 or any(type(row) is not dict for row in result):
            raise RemoteError()
        return result

    def send(self, text: str) -> None:
        # All messages go only to the preconfigured channel, without mentions or link embeds.
        json_request(
            self.client, "POST", self._channel + "/messages", "Bot " + self.config.discord_token,
            payload={"content": text[:1900], "allowed_mentions": {"parse": []}, "flags": 4},
        )


class OpenRouter:
    def __init__(self, client: httpx.Client, config: RestrictedConfig) -> None:
        self.client = client
        self.config = config

    def analyze(
        self, context: dict[str, object], *, price_cap: dict[str, int] | None = None,
    ) -> str:
        provider: dict[str, object] = {"data_collection": "deny", "zdr": True}
        token_limit = {"max_completion_tokens": 500}
        if price_cap is not None:
            provider.update({"max_price": dict(price_cap), "require_parameters": True,
                             "allow_fallbacks": False})
            token_limit = {"max_tokens": 500}
        response = json_request(
            self.client, "POST", OPENROUTER_URL, "Bearer " + self.config.openrouter_key,
            payload={
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": (
                        "Summarize only the supplied sanitized BTC research observation in Thai. "
                        "Distinguish forward signals from portfolio hours and historical memory. "
                        "Do not infer realized returns, approve promotion, issue commands "
                        "or recommend orders. "
                        "Mention uncertainty; this is advisory only. Use concise plain text."
                    )},
                    {"role": "user", "content": json.dumps(context, ensure_ascii=True, allow_nan=False)},
                ],
                **token_limit, "stream": False,
                "provider": provider,
            },
        )
        try:
            if type(response) is not dict or "error" in response:
                raise ValueError("invalid provider result")
            choice = response["choices"][0]
            message = choice["message"]
            if message.get("tool_calls") or message.get("function_call"):
                raise ValueError("unexpected provider tool call")
            text = message["content"]
            if type(text) is not str or not text.strip():
                raise ValueError("empty provider result")
        except (KeyError, IndexError, TypeError, AttributeError, ValueError):
            raise RemoteError() from None
        # Defensive only: model was never given these keys in its messages.
        for secret in (self.config.openrouter_key, self.config.discord_token):
            text = text.replace(secret, "[REDACTED]")
        clean = "".join(ch for ch in text if ch == "\n" or ch.isprintable()).strip()[:1600]
        if not clean:
            raise RemoteError()
        return clean
