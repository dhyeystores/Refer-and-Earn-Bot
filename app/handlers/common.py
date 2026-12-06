"""Shared context, formatting utilities, and permission guards for handlers."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.db import BotDatabase
from app.telegram import TelegramClient

_bot_username_cache: dict[str, str] = {}


@dataclass
class BotContext:
    """Normalized request context passed to command and state handlers."""

    chat_id: int
    user_id: int
    first_name: str
    username: str | None
    message_id: int | None
    text: str
    args: str
    reply_to_message: dict[str, Any] | None
    is_callback: bool
    user_doc: dict[str, Any]
    db: BotDatabase
    tg: TelegramClient
    settings: Settings
    public_base_url: str = ""


def format_num(value: float) -> str:
    """Format a numeric coin/currency amount without trailing .0 when whole."""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def format_inr(amount: float, rate: float) -> str:
    """Convert coin amount to fiat currency display string."""
    return format_num(amount * rate)


def escape_html(value: Any) -> str:
    """Escape dynamic text for Telegram HTML parse_mode."""
    return html.escape(str(value or ""))


def render_template(template: str, **values: Any) -> str:
    """Safely substitute placeholders without raising on unmatched braces."""
    rendered = template
    for key, val in values.items():
        rendered = rendered.replace("{" + key + "}", str(val))
    return rendered


def parse_int_arg(raw: str) -> int | None:
    """Parse a Telegram numeric ID from user input."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def parse_float_arg(raw: str) -> float | None:
    """Parse a numeric float value from user input."""
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val != val:  # NaN check
        return None
    return val


async def get_bot_username(ctx: BotContext, config: dict[str, Any] | None = None) -> str:
    """Resolve and cache the bot's username from DB config or Telegram getMe."""
    cfg = config or ctx.db.get_bot_config()
    configured = str(cfg.get("bot_username") or "").strip().lstrip("@")
    if configured:
        return configured

    cached = _bot_username_cache.get(ctx.settings.bot_token)
    if cached:
        return cached

    me = await ctx.tg.get_me()
    if me.get("ok") and me.get("result", {}).get("username"):
        username = str(me["result"]["username"])
        _bot_username_cache[ctx.settings.bot_token] = username
        ctx.db.update_bot_config({"bot_username": username})
        return username
    return "YourBot"


async def check_required_channel(ctx: BotContext, config: dict[str, Any]) -> bool:
    """Verify optional required_channel membership; returns True if allowed."""
    channel = str(config.get("required_channel") or "").strip()
    if not channel or ctx.db.is_user_admin(ctx.user_id):
        return True

    res = await ctx.tg.get_chat_member(channel, ctx.user_id)
    if not res.get("ok"):
        return True

    status = (res.get("result") or {}).get("status", "")
    if status in {"left", "kicked"}:
        buttons: list[list[dict[str, str]]] = []
        if channel.startswith("@"):
            buttons.append(
                [{"text": "📢 Join Channel", "url": f"https://t.me/{channel.lstrip('@')}"}]
            )
        buttons.append([{"text": "✅ I Joined", "callback_data": "/start"}])
        await ctx.tg.send_message(
            ctx.chat_id,
            f"📢 Please join <b>{escape_html(channel)}</b> first to use this bot.",
            parse_mode="HTML",
            reply_markup={"inline_keyboard": buttons},
        )
        return False
    return True


async def require_admin(ctx: BotContext) -> bool:
    """Check admin privilege and reply with an error message if unauthorized."""
    if ctx.db.is_user_admin(ctx.user_id):
        return True
    await ctx.tg.send_message(ctx.chat_id, "⛔ You are not an admin.")
    return False


async def require_owner(ctx: BotContext) -> bool:
    """Check owner privilege and reply with an error message if unauthorized."""
    if ctx.settings.owner_id and ctx.user_id == ctx.settings.owner_id:
        return True
    await ctx.tg.send_message(ctx.chat_id, "⛔ You are not authorized to use this command.")
    return False
