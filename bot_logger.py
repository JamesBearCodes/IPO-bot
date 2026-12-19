"""
Centralized async logger that writes bot events, commands, moderation actions,
warnings, and errors to stdout and batches them into Discord's #botlog_bot channel.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections import deque
from datetime import datetime, timezone
from typing import Optional

import discord

from config import BOT_LOG_CHANNEL_ID, BOT_LOG_CHANNEL_NAME, DISCORD_TOKEN, GUILD_ID

_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{23,28}\.[A-Za-z0-9_-]{6,7}\.[A-Za-z0-9_-]{27,}")
_MAX_QUEUE = 500
_MAX_MSG_LEN = 1900
_FLUSH_INTERVAL = 2.0

_queue: deque[str] = deque(maxlen=_MAX_QUEUE)
_bot_ref: Optional[discord.Client] = None
_flush_task: Optional[asyncio.Task] = None
_cached_channel_id: Optional[int] = None
_warned_missing: bool = False
_handler_attached: bool = False


def redact_secrets(text: str) -> str:
    """Strip bot tokens from log lines before sending to Discord."""
    s = str(text or "")
    if DISCORD_TOKEN:
        s = s.replace(DISCORD_TOKEN, "[REDACTED_TOKEN]")
    return _TOKEN_RE.sub("[REDACTED_TOKEN]", s)


def _norm_channel_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()


async def _resolve_log_channel(bot: discord.Client) -> Optional[discord.TextChannel]:
    global _cached_channel_id, _warned_missing

    if _cached_channel_id:
        ch = bot.get_channel(_cached_channel_id)
        if isinstance(ch, discord.TextChannel):
            return ch
        _cached_channel_id = None

    if BOT_LOG_CHANNEL_ID:
        ch = bot.get_channel(BOT_LOG_CHANNEL_ID)
        if isinstance(ch, discord.TextChannel):
            _cached_channel_id = ch.id
            return ch
        try:
            fetched = await bot.fetch_channel(BOT_LOG_CHANNEL_ID)
            if isinstance(fetched, discord.TextChannel):
                _cached_channel_id = fetched.id
                return fetched
        except Exception:
            pass
        if not _warned_missing:
            _warned_missing = True
            print(f"[bot_logger] Warning: BOT_LOG_CHANNEL_ID={BOT_LOG_CHANNEL_ID} not found or not a text channel.")
        return None

    target_raw = BOT_LOG_CHANNEL_NAME.lower().strip()
    target_norm = _norm_channel_name(target_raw)
    guilds = list(bot.guilds)
    if GUILD_ID:
        guilds.sort(key=lambda g: 0 if g.id == GUILD_ID else 1)

    for guild in guilds:
        # 1. Exact case-insensitive match (e.g. botlog_bot)
        for ch in guild.text_channels:
            if ch.name.lower() == target_raw:
                _cached_channel_id = ch.id
                _warned_missing = False
                return ch
        # 2. Normalized match (e.g. botlog-bot / botlog bot)
        for ch in guild.text_channels:
            if _norm_channel_name(ch.name) == target_norm:
                _cached_channel_id = ch.id
                _warned_missing = False
                return ch

    if not _warned_missing and guilds:
        _warned_missing = True
        print(
            f"[bot_logger] Warning: text channel '#{BOT_LOG_CHANNEL_NAME}' not found. "
            "Create it or set BOT_LOG_CHANNEL_ID in .env to enable Discord log dumping."
        )
    return None


def log_event(category: str, message: str, level: str = "INFO") -> None:
    """Format, print to stdout, and enqueue a log line for #botlog_bot (non-blocking, safe anywhere)."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    lvl = (level or "INFO").upper()
    cat = (category or "BOT").upper()
    clean_msg = redact_secrets(message).replace("```", "'''").strip()
    if len(clean_msg) > 1500:
        clean_msg = clean_msg[:1497] + "..."
    line = f"[{ts} UTC] [{lvl}] [{cat}] {clean_msg}"
    print(line)
    _queue.append(line)


class _DiscordLogHandler(logging.Handler):
    """Forwards WARNING+ records from Python/discord.py logging into #botlog_bot."""

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("bot_logger"):
            return
        try:
            msg = self.format(record)
        except Exception:
            return
        clean = redact_secrets(msg).replace("```", "'''").strip()
        if len(clean) > 1200:
            clean = clean[:1197] + "..."
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        _queue.append(f"[{ts} UTC] [{record.levelname}] [{record.name}] {clean}")


async def _flush_loop() -> None:
    global _bot_ref
    while True:
        await asyncio.sleep(_FLUSH_INTERVAL)
        if not _queue or _bot_ref is None or not _bot_ref.is_ready():
            continue
        ch = await _resolve_log_channel(_bot_ref)
        if ch is None:
            continue

        batch: list[str] = []
        total_len = 0
        while _queue:
            nxt = _queue[0]
            add_len = len(nxt) + (1 if batch else 0)
            if batch and total_len + add_len > _MAX_MSG_LEN - 12:
                break
            line = _queue.popleft()
            if len(line) > _MAX_MSG_LEN - 12:
                line = line[: _MAX_MSG_LEN - 15] + "..."
            batch.append(line)
            total_len += len(line) + (1 if len(batch) > 1 else 0)

        if not batch:
            continue
        payload = "```log\n" + "\n".join(batch) + "\n```"
        try:
            await ch.send(payload, allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:
            print(f"[bot_logger] Failed to send log batch to #{ch.name}: {exc}")
            # Avoid losing messages only briefly; drop if persistently failing
            if len(_queue) < _MAX_QUEUE - len(batch):
                for line in reversed(batch):
                    _queue.appendleft(line)
            await asyncio.sleep(10.0)


def setup_bot_logger(bot: discord.Client) -> None:
    """Attach the bot client, Python WARNING+ logging bridge, and background flush loop."""
    global _bot_ref, _flush_task, _handler_attached
    _bot_ref = bot

    if not _handler_attached:
        handler = _DiscordLogHandler(level=logging.WARNING)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logging.getLogger("discord").addHandler(handler)
        _handler_attached = True

    if _flush_task is None or _flush_task.done():
        _flush_task = asyncio.create_task(_flush_loop())
