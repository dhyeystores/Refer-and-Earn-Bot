"""Shared context, dynamic text rendering, membership checks, and auth guards."""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from typing import Any

from app.config import DEFAULT_BOT_COMMANDS, DEFAULT_COMMAND_TEXTS, Settings
from app.db import BotDatabase
from app.telegram import TelegramClient

_bot_username_cache: dict[str, str] = {}
_synced_commands_cache: dict[str, str] = {}


@dataclass
class BotContext:
    """Normalized request context passed to command and state handlers."""

    chat_id: int
    user_id: int
    first_name: str
    last_name: str | None
    username: str | None
    message_id: int | None
    text: str
    args: str
    reply_to_message: dict[str, Any] | None
    contact: dict[str, Any] | None
    is_callback: bool
    callback_query_id: str | None
    user_doc: dict[str, Any]
    db: BotDatabase
    tg: TelegramClient
    settings: Settings
    public_base_url: str = ""


def format_num(value: float) -> str:
    """Format a numeric point/currency amount without trailing .0 when whole."""
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def format_inr(amount: float, rate: float) -> str:
    """Convert point amount to fiat currency display string."""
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


def format_user_link(
    user_id: int,
    first_name: str,
    last_name: str | None = None,
    username: str | None = None,
) -> str:
    """Build an HTML clickable profile link for a Telegram user."""
    full_name = f"{first_name or ''} {last_name or ''}".strip() or "User"
    if username:
        url = f"https://t.me/{escape_html(username)}"
    else:
        url = f"tg://user?id={user_id}"
    return f'<a href="{url}">{escape_html(full_name)}</a>'


def render_dynamic_text(
    config: dict[str, Any],
    key: str,
    *,
    ctx: BotContext | None = None,
    **extra: Any,
) -> str:
    """Render any dynamic command text template from MongoDB with global & local variables."""
    texts = config.get("texts") if isinstance(config.get("texts"), dict) else {}
    template = str(texts.get(key) or DEFAULT_COMMAND_TEXTS.get(key) or "")

    coin_name = escape_html(config.get("coin_name") or "PTS")
    currency_symbol = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 1.0))

    values: dict[str, Any] = {
        "bot_name": escape_html(config.get("bot_name") or "Refer & Earn Bot"),
        "bot_username": escape_html(config.get("bot_username") or "YourBot"),
        "coin_name": coin_name,
        "currency_symbol": currency_symbol,
        "wallet_type": escape_html(config.get("wallet_type") or "UPI ID"),
        "bonus": format_num(float(config.get("bonus", 10.0))),
        "bonus_interval": format_num(float(config.get("bonus_cooldown_hours", 24.0))),
        "per_refer": format_num(float(config.get("ref_bonus", 5.0))),
        "min_withdraw": format_num(float(config.get("min_withdraw", 50.0))),
        "max_withdraw": format_num(float(config.get("max_withdraw", 5000.0))),
        "powered_by_text": escape_html(config.get("powered_by_text") or "Dhyey Stores"),
        "powered_by_url": escape_html(config.get("powered_by_url") or "https://t.me/dhyeygotyou"),
    }

    if ctx is not None:
        full_name = f"{ctx.first_name} {ctx.last_name or ''}".strip() or ctx.first_name
        user = ctx.user_doc or {}
        bal = float(user.get("balance", 0.0))
        locked = float(user.get("locked_balance", 0.0))
        values.update(
            {
                "user_id": ctx.user_id,
                "first_name": escape_html(ctx.first_name),
                "full_name": escape_html(full_name),
                "username": escape_html(ctx.username or "N/A"),
                "balance": format_num(bal),
                "locked_balance": format_num(locked),
                "fiat_value": format_inr(bal, rate),
                "referral_count": int(user.get("referral_count", 0)),
                "referral_earned": format_num(float(user.get("referral_earned", 0.0))),
                "wallet": escape_html(user.get("wallet") or "not set"),
            }
        )

    values.update(extra)
    return render_template(template, **values)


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


async def verify_membership_channels(
    ctx: BotContext, config: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Return (unjoined_channels, admin_error_channels) for configured channels."""
    channels = [
        str(c).strip()
        for c in (config.get("membership_channels") or [])
        if str(c).strip()
    ]
    if not channels or ctx.db.is_user_admin(ctx.user_id):
        return [], []

    unjoined: list[str] = []
    admin_errors: list[str] = []
    for ch in channels:
        res = await ctx.tg.get_chat_member(ch, ctx.user_id)
        if not res.get("ok"):
            admin_errors.append(ch)
            continue
        status = (res.get("result") or {}).get("status", "")
        if status in {"left", "kicked"}:
            unjoined.append(ch)
    return unjoined, admin_errors


def build_join_channels_keyboard(channels: list[str]) -> dict[str, Any]:
    """Build inline URL buttons (2 per row) + Joined confirmation button."""
    rows: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for ch in channels:
        url = (
            f"https://t.me/{ch.lstrip('@')}"
            if ch.startswith("@")
            else f"https://t.me/c/{ch.replace('-100', '')}"
        )
        row.append({"text": ch, "url": url})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "✅ Check", "callback_data": "/joined"}])
    return {"inline_keyboard": rows}


async def check_required_channel(ctx: BotContext, config: dict[str, Any]) -> bool:
    """Verify mandatory membership channels; prompts user and returns False if unjoined."""
    unjoined, admin_errors = await verify_membership_channels(ctx, config)
    if admin_errors:
        joined_list = "\n• ".join(admin_errors)
        await ctx.tg.send_message(
            ctx.chat_id,
            f"⚠️ Bot is not admin in these channels:\n• {escape_html(joined_list)}\n\n⏳ Please wait while admin fixes this!",
        )
        return False

    if unjoined:
        all_channels = [
            str(c).strip()
            for c in (config.get("membership_channels") or [])
            if str(c).strip()
        ]
        txt = render_dynamic_text(
            config,
            "txt_start_join_channels",
            ctx=ctx,
            channels=", ".join(unjoined),
        )
        await ctx.tg.send_message(
            ctx.chat_id,
            txt,
            parse_mode="HTML",
            reply_markup=build_join_channels_keyboard(all_channels),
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


def normalize_bot_commands(raw_commands: Any) -> list[dict[str, str]]:
    """Validate and normalize Telegram BotCommand list ([a-z0-9_], 1-32 chars)."""
    if not isinstance(raw_commands, list):
        raise ValueError("bot_commands must be a list")

    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_commands):
        if not isinstance(item, dict):
            raise ValueError(f"Invalid command entry at index {idx}")
        cmd = str(item.get("command") or "").strip().lstrip("/").lower()
        desc = str(item.get("description") or "").strip()
        if not cmd and not desc:
            continue
        if not re.fullmatch(r"[a-z0-9_]{1,32}", cmd):
            raise ValueError(
                f"Invalid command '{cmd}': use 1-32 lowercase letters, digits, or underscores."
            )
        if not desc or len(desc) > 256:
            raise ValueError(
                f"Description for '/{cmd}' must be between 1 and 256 characters."
            )
        if cmd in seen:
            raise ValueError(f"Duplicate command '/{cmd}'")
        seen.add(cmd)
        cleaned.append({"command": cmd, "description": desc})
    return cleaned


async def ensure_commands_synced(
    db: BotDatabase,
    tg: TelegramClient,
    settings: Settings,
    config: dict[str, Any] | None = None,
    *,
    force: bool = False,
) -> dict[str, Any] | None:
    """Sync configured bot commands to Telegram on /start or when changed."""
    if not settings.bot_token:
        return None

    cfg = config or db.get_bot_config()
    if not force and not cfg.get("auto_sync_commands", True):
        return None

    raw_cmds = cfg.get("bot_commands")
    if raw_cmds is None:
        raw_cmds = DEFAULT_BOT_COMMANDS
    try:
        commands = normalize_bot_commands(raw_cmds)
    except ValueError:
        commands = DEFAULT_BOT_COMMANDS

    payload_hash = hashlib.sha256(
        f"{settings.bot_token}:{json.dumps(commands, sort_keys=True)}".encode("utf-8")
    ).hexdigest()

    if (
        not force
        and (
            _synced_commands_cache.get(settings.bot_token) == payload_hash
            or cfg.get("commands_sync_hash") == payload_hash
        )
    ):
        _synced_commands_cache[settings.bot_token] = payload_hash
        return None

    res = await tg.set_my_commands(commands)
    if res.get("ok"):
        _synced_commands_cache[settings.bot_token] = payload_hash
        db.update_bot_config({"commands_sync_hash": payload_hash})
    return res
