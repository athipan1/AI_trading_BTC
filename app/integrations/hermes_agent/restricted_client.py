"""Phase 5.9.0.3: trusted, fixed-command Discord/OpenRouter research client.

No full Hermes runtime, arbitrary messages to LLM, shell, dynamic tool calls or approvals.
"""
from __future__ import annotations

import argparse
import fcntl
import getpass
import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from app.integrations.hermes_agent.model_router import SecureModelRouter
from app.integrations.hermes_agent.restricted_config import ID, RestrictedConfig, load_config, setup
from app.integrations.hermes_agent.restricted_gateway import RestrictedGateway
from app.integrations.hermes_agent.restricted_transport import (
    DiscordREST,
    OpenRouter,
    RemoteError,
    new_client,
)
from app.integrations.hermes_agent.runtime_lock import private_fd
from app.integrations.hermes_agent.secure_policy import private_root

LOGGER = logging.getLogger(__name__)
COMMANDS = frozenset({
    "!btc help", "!btc status", "!btc analyze", "!btc memory", "!btc propose", "!btc models",
})
DISCORD_EPOCH_MS = 1420070400000
MAX_MESSAGE_AGE = 120
MAX_ANALYSES_PER_HOUR = 10
ANALYSIS_COOLDOWN = 60


def message_id(message: dict[str, object]) -> int:
    value = message.get("id")
    return int(value) if isinstance(value, str) and ID.fullmatch(value) else 0


def authorized_command(message: dict[str, object], cfg: RestrictedConfig, now: float) -> str | None:
    author = message.get("author")
    msg_id = message_id(message)
    created = ((msg_id >> 22) + DISCORD_EPOCH_MS) / 1000
    if (
        msg_id == 0 or not 0 <= now - created <= MAX_MESSAGE_AGE
        or message.get("channel_id") != cfg.channel_id
        or ("guild_id" in message and message["guild_id"] != cfg.guild_id)
        or type(author) is not dict or author.get("id") != cfg.user_id
        or author.get("bot", False) is not False or author.get("system", False) is not False
        or message.get("webhook_id") is not None or message.get("type") != 0
        or message.get("edited_timestamp") is not None
        or message.get("attachments") or message.get("embeds")
    ):
        return None
    content = message.get("content")
    return content if type(content) is str and content in COMMANDS else None


class AnalysisBudget:
    def __init__(self) -> None:
        self.calls: deque[float] = deque()

    def reserve(self, now: float) -> bool:
        while self.calls and now - self.calls[0] >= 3600:
            self.calls.popleft()
        if len(self.calls) >= MAX_ANALYSES_PER_HOUR:
            return False
        if self.calls and now - self.calls[-1] < ANALYSIS_COOLDOWN:
            return False
        self.calls.append(now)
        return True


class ResearchClient:
    def __init__(self, gateway: RestrictedGateway, provider: OpenRouter | SecureModelRouter) -> None:
        self.gateway = gateway
        self.provider = provider
        self.budget = AnalysisBudget()

    def _read(self, tool: str) -> dict[str, object]:
        return self.gateway.dispatch({"tool": tool, "arguments": {}})

    def respond(self, command: str, *, now: float) -> str:
        if command not in COMMANDS:
            return "DENIED"
        if command == "!btc help":
            return (
                "Restricted research only: !btc status | !btc analyze | "
                "!btc memory | !btc propose | !btc models"
            )
        if command == "!btc models":
            if isinstance(self.provider, SecureModelRouter):
                return "Model router (cached state): " + json.dumps(self.provider.describe())
            return "Model router: NOT_CONFIGURED"
        if command == "!btc propose":
            item = self._read("propose_memory_capture")
            if item.get("status") != "PROPOSED":
                return "Proposal unavailable: " + str(item.get("status", "UNKNOWN"))
            return (
                "PROPOSED — not approved. Observation digest: " + str(item["digest"])
                + "\nReview and create a request in the trusted local terminal. No Discord approval."
            )
        if command == "!btc memory":
            memory = self._read("get_research_memory")
            if memory.get("status") != "AVAILABLE":
                return "Approved memory: " + str(memory.get("status", "UNKNOWN"))
            items = memory["items"]
            latest = items[0]["captured_at"] if items else "none"
            return f"Approved historical observations: {len(items)}. Latest capture: {latest}. Not live OOS."
        result = self._read("get_research_status")
        if result.get("status") != "AVAILABLE":
            return "Research snapshot: " + str(result.get("status", "UNKNOWN")) + ". No live analysis."
        data = result["data"]
        gate = data["portfolio_promotion_gate"]
        shadow = data["shadow_trading"]
        signals = data["forward_oos"]["signals"]
        status = (
            f"Snapshot: AVAILABLE | captured {result['captured_at']}\n"
            f"Forward OOS: {signals['current']}/{signals['required']}\n"
            f"Portfolio hours: {gate['observed_hours']}/{gate['required_hours']}\n"
            f"Integrity: {data['integrity']['operational_state']} | "
            f"Candidate V2: {data['candidate_v2']['operational_state']}\n"
            f"Gate: {gate['state']} | Shadow: {shadow['state']}\n"
            "Read-only; no trading or promotion authority."
        )
        if command == "!btc status":
            return status
        if not self.budget.reserve(now):
            return "Analysis rate limit reached. Use !btc status for local evidence."
        try:
            text = self.provider.analyze(result)
        except RemoteError:
            detail = ""
            if isinstance(self.provider, SecureModelRouter):
                detail = "Router: " + json.dumps(self.provider.describe()) + "\n"
            return "OpenRouter unavailable. No analysis generated.\n" + detail + status
        model = ""
        if isinstance(self.provider, SecureModelRouter):
            model = f"Requested model: {self.provider.last_model}\n"
        return "AI advisory (not an order or approval):\n" + model + text


def new_commands(
    rows: list[dict[str, object]], cfg: RestrictedConfig, cursor: int, now: float,
) -> tuple[int, list[str]]:
    """Consume IDs before handling commands; invalid messages never reach the research client."""
    commands = []
    for row in sorted(rows, key=message_id):
        current = message_id(row)
        if current <= cursor:
            continue
        cursor = current
        command = authorized_command(row, cfg, now)
        if command is not None:
            commands.append(command)
    return cursor, commands


def poll(
    root: Path, cfg: RestrictedConfig, *, allow_paid: bool = False,
    should_stop: Callable[[], bool] | None = None,
    on_health: Callable[[str], None] | None = None,
) -> None:
    # Manual and managed clients share the same exclusive lock.
    with os.fdopen(private_fd(root / "restricted-client.lock"), "a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if should_stop is not None and should_stop():
            return
        with new_client() as client:
            discord = DiscordREST(client, cfg)
            router = SecureModelRouter(client, cfg, allow_paid=allow_paid)
            research = ResearchClient(RestrictedGateway(root), router)
            discord.verify_channel()
            # Ignore all existing messages on launch, even if still fresh.
            cursor = max((message_id(row) for row in discord.recent()), default=0)
            cursor = max(cursor, ((int(time.time() * 1000) - DISCORD_EPOCH_MS) << 22) | ((1 << 22) - 1))
            if should_stop is not None and should_stop():
                return
            LOGGER.info("Restricted Discord client ready")
            if on_health is not None:
                on_health("RUNNING")
            while should_stop is None or not should_stop():
                delay = 5
                try:
                    cursor, commands = new_commands(discord.recent(), cfg, cursor, time.time())
                    # Advance cursor before side effects; never retry a failed send or paid request.
                    for command in commands:
                        if should_stop is not None and should_stop():
                            return
                        discord.verify_channel()
                        if should_stop is not None and should_stop():
                            return
                        reply = research.respond(command, now=time.monotonic())
                        if should_stop is not None and should_stop():
                            return
                        discord.send(reply)
                    if on_health is not None:
                        on_health("RUNNING")
                except RemoteError as exc:
                    LOGGER.warning("Restricted remote request failed")
                    if exc.code in (401, 403, 404):
                        raise
                    delay = 60
                    if on_health is not None:
                        on_health("DEGRADED")
                deadline = time.monotonic() + delay
                while time.monotonic() < deadline:
                    if should_stop is not None and should_stop():
                        return
                    time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("setup", "check", "run", "models"))
    parser.add_argument("--allow-configured-paid", action="store_true",
                        help="Explicit operator opt-in for the configured paid model only")
    args = parser.parse_args()
    if args.allow_configured_paid and args.command not in ("run", "models"):
        parser.error("paid opt-in applies only to run or models")
    os.umask(0o077)
    logging.basicConfig(level=logging.WARNING)
    LOGGER.setLevel(logging.INFO)
    # Never emit httpx URLs or low-level transport diagnostics.
    logging.getLogger("httpx").setLevel(logging.CRITICAL)
    logging.getLogger("httpcore").setLevel(logging.CRITICAL)
    try:
        root = private_root()
        if args.command == "setup":
            setup(root)
            print("Restricted AI credentials saved; client not started")
        else:
            cfg = load_config(root)
            if args.command == "check":
                with new_client() as client:
                    DiscordREST(client, cfg).verify_channel()
                print(json.dumps({"configuration": "PASS", "discord_channel": "PASS",
                                  "openrouter": "NOT_TESTED", "full_hermes": "BLOCKED"}))
            elif args.command == "models":
                with new_client() as client:
                    router = SecureModelRouter(client, cfg, allow_paid=args.allow_configured_paid)
                    models = router.discover()
                print(json.dumps({**router.describe(), "models": models}))
                return 1 if router.state == "DISCOVERY_FAILED" else 0
            else:
                poll(root, cfg, allow_paid=args.allow_configured_paid)
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RemoteError, EOFError, getpass.GetPassWarning, NotImplementedError):
        LOGGER.error("Restricted client blocked or stopped; no trading authority granted")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
