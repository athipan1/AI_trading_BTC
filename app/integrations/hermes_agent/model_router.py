"""Fail-closed model discovery and bounded fallback for the trusted research client."""
from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal, InvalidOperation

import httpx

from app.integrations.hermes_agent.restricted_config import MODEL, RestrictedConfig
from app.integrations.hermes_agent.restricted_transport import OpenRouter, RemoteError, json_request

CATALOG_URL = (
    "https://openrouter.ai/api/v1/models?input_modalities=text&output_modalities=text"
    "&endpoints=%2Fapi%2Fv1%2Fchat%2Fcompletions&zdr=true"
)
ZDR_URL = "https://openrouter.ai/api/v1/endpoints/zdr"
CHAT_PATH = "/api/v1/chat/completions"
CATALOG_BYTES = 4_000_000
CACHE_SECONDS = 300
DISCOVERY_FAILURE_SECONDS = 60
MODEL_COOLDOWN = 900
MAX_ATTEMPTS = 2
MAX_CALLS_PER_HOUR = 10
FREE_CAP = {"prompt": 0, "completion": 0, "request": 0, "image": 0}
PAID_CAP = {"prompt": 1, "completion": 5, "request": 0, "image": 0}
BLOCKED_SLUG_PARTS = ("decider", "toolcall", "rerank", "embedding", "classify", "moderation")
CACHE_FIELDS = {"input_cache_read", "input_cache_write", "cache_read", "cache_write"}


def valid_model(value: object) -> bool:
    return (
        isinstance(value, str) and len(value) <= 120 and MODEL.fullmatch(value) is not None
        and not value.startswith("openrouter/")
        and not any(part in value.lower() for part in BLOCKED_SLUG_PARTS)
    )


def price_ok(value: object, *, paid: bool) -> bool:
    """Catalog prices are USD per token; routing caps are USD per million tokens."""
    if type(value) is not dict or not {"prompt", "completion"} <= value.keys():
        return False
    try:
        for key, raw in value.items():
            if type(raw) not in (str, int, float):
                return False
            amount = Decimal(str(raw))
            if not amount.is_finite() or amount < 0:
                return False
            limit = Decimal(0)
            if paid and key in ({"prompt"} | CACHE_FIELDS):
                limit = Decimal("0.000001")
            if paid and key == "completion":
                limit = Decimal("0.000005")
            if amount > limit:
                return False
    except (InvalidOperation, ValueError):
        return False
    return True


def entries(payload: object) -> list[dict[str, object]]:
    if type(payload) is not dict or type(payload.get("data")) is not list:
        raise RemoteError()
    rows = payload["data"]
    if len(rows) > 10000 or any(type(row) is not dict for row in rows):
        raise RemoteError()
    return rows


def text_chat(row: dict[str, object]) -> bool:
    architecture = row.get("architecture")
    paths = row.get("endpoints")
    params = row.get("supported_parameters")
    if type(architecture) is not dict or type(paths) is not list or type(params) is not list:
        return False
    inputs = architecture.get("input_modalities")
    outputs = architecture.get("output_modalities")
    return (
        type(inputs) is list and "text" in inputs and outputs == ["text"]
        and CHAT_PATH in paths and "max_tokens" in params
    )


def select_models(
    catalog: object, endpoints: object, configured: str, *, allow_paid: bool = False,
) -> tuple[str, ...]:
    """Intersect text-chat metadata and ZDR endpoint metadata, never trust just a free suffix."""
    eligible: set[str] = set()
    for row in entries(catalog):
        model = row.get("id")
        if not valid_model(model) or not text_chat(row):
            continue
        paid = not model.endswith(":free")
        if paid and (not allow_paid or model != configured):
            continue
        if price_ok(row.get("pricing"), paid=paid):
            eligible.add(model)
    result: set[str] = set()
    for row in entries(endpoints):
        model = row.get("model_id")
        if not isinstance(model, str) or model not in eligible:
            continue
        params = row.get("supported_parameters")
        if type(params) is not list or "max_tokens" not in params:
            continue
        if price_ok(row.get("pricing"), paid=not model.endswith(":free")):
            result.add(model)
    return tuple(sorted(result, key=lambda model: (
        not model.endswith(":free"), model != configured, model,
    )))


class SecureModelRouter:
    def __init__(
        self, client: httpx.Client, config: RestrictedConfig, *,
        allow_paid: bool = False, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.config = config
        self.allow_paid = allow_paid
        self.clock = clock
        self._models: tuple[str, ...] = ()
        self._expires = float("-inf")
        self._blocked: dict[str, float] = {}
        self._calls: deque[float] = deque()
        self._global_until = float("-inf")
        self.last_model: str | None = None
        self.last_code: int | None = None
        self.state = "NOT_TESTED"

    def discover(self) -> tuple[str, ...]:
        now = self.clock()
        if now < self._expires:
            return self._models
        self._models = ()
        self._blocked = {m: expiry for m, expiry in self._blocked.items() if expiry > now}
        auth = "Bearer " + self.config.openrouter_key
        try:
            catalog = json_request(self.client, "GET", CATALOG_URL, auth, max_bytes=CATALOG_BYTES)
            endpoints = json_request(self.client, "GET", ZDR_URL, auth, max_bytes=CATALOG_BYTES)
            self._models = select_models(catalog, endpoints, self.config.model, allow_paid=self.allow_paid)
        except RemoteError as exc:
            self.last_code = exc.code
            self.state = "DISCOVERY_FAILED"
            self._expires = self.clock() + DISCOVERY_FAILURE_SECONDS
            return ()
        self._expires = self.clock() + CACHE_SECONDS
        self.state = "CANDIDATES_AVAILABLE" if self._models else "NO_ELIGIBLE_MODEL"
        self.last_code = None
        return self._models

    def describe(self) -> dict[str, object]:
        now = self.clock()
        return {
            "mode": "FREE_FIRST_CONFIGURED_PAID_OPT_IN" if self.allow_paid else "FREE_ONLY",
            "state": self.state,
            "zdr_required": True,
            "catalog_fresh": now < self._expires and self.state != "DISCOVERY_FAILED",
            "eligible_models": len(self._models) if now < self._expires else 0,
            "last_model": self.last_model,
            "last_http_code": self.last_code,
        }

    def _reserve(self, now: float) -> bool:
        while self._calls and now - self._calls[0] >= 3600:
            self._calls.popleft()
        if len(self._calls) >= MAX_CALLS_PER_HOUR:
            return False
        self._calls.append(now)
        return True

    def analyze(self, context: dict[str, object]) -> str:
        # Discovery sends no research payload. Only a trusted caller may supply context.
        now = self.clock()
        if now < self._global_until:
            self.state = "PROVIDER_COOLDOWN"
            raise RemoteError(self.last_code or 0)
        models = self.discover()
        if not models:
            raise RemoteError(self.last_code or 0)
        # Retain free-first policy, then prefer a recently successful model in that tier.
        models = tuple(sorted(models, key=lambda model: (
            not model.endswith(":free"), model != self.last_model,
        )))
        attempts = 0
        for model in models:
            now = self.clock()
            if now >= self._expires:
                self.state = "CATALOG_EXPIRED"
                break
            if now < self._blocked.get(model, float("-inf")):
                continue
            if attempts >= MAX_ATTEMPTS:
                break
            if not self._reserve(now):
                self.state = "REQUEST_BUDGET_EXHAUSTED"
                raise RemoteError()
            attempts += 1
            paid = not model.endswith(":free")
            try:
                text = OpenRouter(self.client, replace(self.config, model=model)).analyze(
                    context, price_cap=PAID_CAP if paid else FREE_CAP,
                )
            except RemoteError as exc:
                self.last_code = exc.code
                if exc.code == 404:
                    self._blocked[model] = self.clock() + MODEL_COOLDOWN
                    continue
                # Do not retry ambiguous, auth, quota, billing or provider errors.
                self._global_until = self.clock() + DISCOVERY_FAILURE_SECONDS
                self.state = "PROVIDER_ERROR"
                raise
            self.last_model = model
            self.last_code = None
            self.state = "AVAILABLE"
            return text
        self.state = "NO_AVAILABLE_MODEL"
        raise RemoteError(self.last_code or 0)
