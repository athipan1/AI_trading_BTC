"""Operator-only AI credentials. Never load trading .env or inherited API keys."""
from __future__ import annotations

import getpass
import json
import os
import re
import stat
import sys
import tempfile
import warnings
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "restricted-ai.json"
MAX_CONFIG = 8192
ID = re.compile(r"[1-9][0-9]{16,19}", re.ASCII)
MODEL = re.compile(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.:-]+", re.ASCII)
TOKEN = re.compile(r"[a-zA-Z0-9_.-]{20,512}", re.ASCII)
FIELDS = frozenset({"guild_id", "channel_id", "user_id", "model", "openrouter_key", "discord_token"})


@dataclass(frozen=True)
class RestrictedConfig:
    guild_id: str
    channel_id: str
    user_id: str
    model: str
    openrouter_key: str = field(repr=False)
    discord_token: str = field(repr=False)

    @classmethod
    def parse(cls, raw: object) -> RestrictedConfig:
        if type(raw) is not dict or set(raw) != FIELDS:
            raise ValueError("invalid restricted configuration")
        if any(type(raw[key]) is not str for key in FIELDS):
            raise ValueError("invalid restricted configuration field")
        if any(ID.fullmatch(raw[key]) is None for key in ("guild_id", "channel_id", "user_id")):
            raise ValueError("explicit Discord snowflake IDs required")
        if (
            len(raw["model"]) > 120 or not MODEL.fullmatch(raw["model"])
            or raw["model"] in ("openrouter/auto", "openrouter/free")
        ):
            raise ValueError("explicit OpenRouter model required")
        if any(not TOKEN.fullmatch(raw[key]) for key in ("openrouter_key", "discord_token")):
            raise ValueError("invalid AI credential format")
        return cls(**raw)


def load_config(root: Path) -> RestrictedConfig:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        meta = os.fstat(directory)
        if meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise PermissionError("private AI directory required")
        fd = os.open(CONFIG_NAME, flags | os.O_NONBLOCK, dir_fd=directory)
        try:
            meta = os.fstat(fd)
            if (
                not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                or meta.st_mode & 0o077 or meta.st_nlink != 1 or meta.st_size > MAX_CONFIG
            ):
                raise PermissionError("private AI credentials required")
            with os.fdopen(os.dup(fd), "rb") as stream:
                raw = stream.read(MAX_CONFIG + 1)
            if len(raw) > MAX_CONFIG:
                raise ValueError("invalid configuration size")
            return RestrictedConfig.parse(json.loads(raw))
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def setup(root: Path) -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PermissionError("interactive operator terminal required")
    raw = {
        "guild_id": input("Discord Server ID: ").strip(),
        "channel_id": input("Private text Channel ID: ").strip(),
        "user_id": input("Authorized Discord User ID: ").strip(),
        "model": input("Explicit OpenRouter model (provider/model): ").strip(),
    }
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        raw["openrouter_key"] = getpass.getpass("OpenRouter API key: ").strip()
        raw["discord_token"] = getpass.getpass("Discord bot token: ").strip()
    RestrictedConfig.parse(raw)
    if input("Type ENABLE RESTRICTED AI to save: ") != "ENABLE RESTRICTED AI":
        raise PermissionError("operator did not confirm")
    temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(raw, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, root / CONFIG_NAME)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
