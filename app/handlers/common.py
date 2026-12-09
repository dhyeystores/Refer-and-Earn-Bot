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
        "welcome_bonus": format_num(float(config.get("welcome_bonus", 5.0))),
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


def reply_keyboard(
    rows: list[list[str]], *, one_time: bool = False
) -> dict[str, Any]:
    """Build a Telegram ReplyKeyboardMarkup from rows of button labels."""
    markup: dict[str, Any] = {
        "keyboard": [[{"text": label} for label in row] for row in rows if row],
        "resize_keyboard": True,
    }
    if one_time:
        markup["one_time_keyboard"] = True
    return markup


def build_main_reply_keyboard(
    config: dict[str, Any], is_admin: bool = False
) -> dict[str, Any]:
    """Build the persistent main Reply Keyboard menu using dynamic button labels."""
    texts = config.get("texts") if isinstance(config.get("texts"), dict) else {}

    def btn(key: str) -> str:
        return str(texts.get(key) or DEFAULT_COMMAND_TEXTS[key])

    rows: list[list[str]] = [
        [btn("btn_profile"), btn("btn_bonus")],
        [btn("btn_referral"), btn("btn_withdraw")],
    ]
    engage_row: list[str] = []
    if config.get("tasks_enabled", True):
        engage_row.append(btn("btn_tasks"))
    if config.get("promo_codes_enabled", True):
        engage_row.append(btn("btn_redeem"))
    if engage_row:
        rows.append(engage_row)
    if config.get("leaderboard_enabled", True):
        rows.append([btn("btn_leaderboard")])
    rows.append([btn("btn_support"), btn("btn_statistics")])
    if is_admin:
        rows.append([btn("btn_admin_panel")])
    return reply_keyboard(rows)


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


def normalize_membership_channels(raw_entries: Any) -> list[dict[str, str]]:
    """Normalize public/private channels and groups into structured dicts."""
    if isinstance(raw_entries, str):
        items: list[Any] = [
            x.strip() for x in raw_entries.replace("\n", ",").split(",") if x.strip()
        ]
    elif isinstance(raw_entries, list):
        items = raw_entries
    else:
        return []

    valid_kinds = {
        "public_channel",
        "private_channel",
        "public_group",
        "private_group",
    }
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()

    for entry in items:
        if isinstance(entry, dict):
            chat_id = str(entry.get("chat_id") or "").strip()
            title = str(entry.get("title") or "").strip()
            invite_link = str(entry.get("invite_link") or "").strip()
            kind = str(entry.get("kind") or "").strip()
        else:
            chat_id = str(entry or "").strip()
            title = ""
            invite_link = ""
            kind = ""

        if not chat_id or chat_id in seen:
            continue
        seen.add(chat_id)

        if kind not in valid_kinds:
            kind = "public_channel" if chat_id.startswith("@") else "private_channel"
        if not title:
            if chat_id.startswith("@"):
                title = chat_id
            elif "group" in kind:
                title = "👥 Join Group"
            else:
                title = "📢 Join Channel"

        cleaned.append(
            {
                "chat_id": chat_id,
                "title": title,
                "invite_link": invite_link,
                "kind": kind,
            }
        )
    return cleaned


def _tg_chat_ref(chat_id: str) -> int | str:
    if re.fullmatch(r"-?\d+", chat_id):
        return int(chat_id)
    return chat_id


async def verify_membership_for_user(
    db: BotDatabase,
    tg: TelegramClient,
    user_id: int,
    config: dict[str, Any],
) -> tuple[list[dict[str, str]], list[str]]:
    """Return (unjoined_entries, admin_error_titles) for any given Telegram user ID."""
    if not config.get("force_sub_enabled", True):
        return [], []

    entries = normalize_membership_channels(config.get("membership_channels") or [])
    if not entries or db.is_user_admin(user_id):
        return [], []

    unjoined: list[dict[str, str]] = []
    admin_errors: list[str] = []
    for entry in entries:
        res = await tg.get_chat_member(_tg_chat_ref(entry["chat_id"]), user_id)
        if not res.get("ok"):
            admin_errors.append(entry["title"])
            continue
        result = res.get("result") or {}
        status = result.get("status", "")
        if status in {"left", "kicked"} or (
            status == "restricted" and not result.get("is_member", True)
        ):
            unjoined.append(entry)
    return unjoined, admin_errors


async def verify_membership_channels(
    ctx: BotContext, config: dict[str, Any]
) -> tuple[list[dict[str, str]], list[str]]:
    """Return (unjoined_entries, admin_error_titles) for the current user."""
    return await verify_membership_for_user(ctx.db, ctx.tg, ctx.user_id, config)


async def _resolve_entry_url(
    ctx: BotContext, entry: dict[str, str], all_entries: list[dict[str, str]]
) -> str | None:
    """Resolve join URL for a public or private channel/group, auto-creating if private."""
    if entry["invite_link"]:
        return entry["invite_link"]
    if entry["chat_id"].startswith("@"):
        return f"https://t.me/{entry['chat_id'].lstrip('@')}"

    target = _tg_chat_ref(entry["chat_id"])
    invite_url = ""
    chat_info = await ctx.tg.get_chat(target)
    if chat_info.get("ok"):
        res = chat_info.get("result") or {}
        invite_url = str(res.get("invite_link") or "")

    if not invite_url:
        created = await ctx.tg.create_chat_invite_link(target, name="Bot Force Join")
        if created.get("ok"):
            invite_url = str((created.get("result") or {}).get("invite_link") or "")

    if invite_url:
        entry["invite_link"] = invite_url
        ctx.db.update_bot_config({"membership_channels": all_entries})
        return invite_url
    return None


async def build_join_channels_keyboard(
    ctx: BotContext,
    entries: list[dict[str, str]],
    all_entries: list[dict[str, str]],
) -> dict[str, Any]:
    """Build inline URL buttons (2 per row) + Check confirmation button."""
    rows: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for entry in entries:
        url = await _resolve_entry_url(ctx, entry, all_entries)
        if not url:
            continue
        row.append({"text": entry["title"], "url": url})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "✅ Check", "callback_data": "/joined"}])
    return {"inline_keyboard": rows}


async def check_required_channel(ctx: BotContext, config: dict[str, Any]) -> bool:
    """Verify mandatory channels & groups; prompts user and returns False if unjoined."""
    unjoined, admin_errors = await verify_membership_channels(ctx, config)
    if admin_errors:
        joined_list = "\n• ".join(admin_errors)
        await ctx.tg.send_message(
            ctx.chat_id,
            f"⚠️ Bot is not admin in:\n• {escape_html(joined_list)}\n\n⏳ Please wait while admin fixes this!",
        )
        return False

    if unjoined:
        all_entries = normalize_membership_channels(
            config.get("membership_channels") or []
        )
        txt = render_dynamic_text(
            config,
            "txt_start_join_channels",
            ctx=ctx,
            channels=", ".join(e["title"] for e in unjoined),
        )
        kb = await build_join_channels_keyboard(ctx, unjoined, all_entries)
        await ctx.tg.send_message(
            ctx.chat_id,
            txt,
            parse_mode="HTML",
            reply_markup=kb,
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


def _parse_chat_id_token(raw: str) -> int | str | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if re.fullmatch(r"-?\d+", cleaned):
        return int(cleaned)
    return cleaned


def resolve_log_target(
    raw_target: str | int | None,
    *,
    default_thread_id: str | int | None = None,
    fallback_chat_id: int | str | None = None,
) -> tuple[int | str | None, int | None]:
    """Parse a log destination supporting Channel, Group, Forum topic, or User PM."""
    thread_id: int | None = None
    if default_thread_id is not None and str(default_thread_id).strip():
        parsed_tid = parse_int_arg(str(default_thread_id))
        if parsed_tid and parsed_tid > 0:
            thread_id = parsed_tid

    raw = str(raw_target or "").strip()
    if raw:
        # Handle t.me/c/<chat_digits>/<topic_id> forum links
        tg_forum = re.match(
            r"^https?://t\.me/c/(\d+)/(\d+)(?:/\d+)?/?$", raw, flags=re.IGNORECASE
        )
        if tg_forum:
            chat_val: int | str = int(f"-100{tg_forum.group(1)}")
            return chat_val, int(tg_forum.group(2))

        # Handle -1001234567890/42, -1001234567890:42, or -1001234567890#42
        split_match = re.match(r"^([^/: #]+)[/: #]+(\d+)$", raw)
        if split_match:
            base_chat = _parse_chat_id_token(split_match.group(1))
            if base_chat is not None:
                return base_chat, int(split_match.group(2))

        chat_val_single = _parse_chat_id_token(raw)
        if chat_val_single is not None:
            return chat_val_single, thread_id

    if fallback_chat_id:
        return fallback_chat_id, thread_id
    return None, None


def get_admin_log_target(
    config: dict[str, Any],
    *,
    fallback_chat_id: int | str | None = None,
    prefer_private_channel: bool = False,
) -> tuple[int | str | None, int | None]:
    """Resolve the destination chat_id and optional forum topic ID for admin/bot logs."""
    primary = str(config.get("log_chat_id") or "").strip()
    secondary = str(config.get("private_log_channel") or "").strip()
    chosen = (secondary or primary) if prefer_private_channel else (primary or secondary)
    return resolve_log_target(
        chosen,
        default_thread_id=config.get("log_topic_id"),
        fallback_chat_id=fallback_chat_id,
    )


async def run_referral_clawback_for_user(
    db: BotDatabase,
    tg: TelegramClient,
    config: dict[str, Any],
    referrer_id: int,
) -> tuple[int, float]:
    """Audit a user's referrals and claw back rewards for banned or unjoined referrals."""
    active_refs = db.list_active_referrals_by_referrer(referrer_id)
    if not active_refs:
        return 0, 0.0

    check_fsub = bool(
        config.get("force_sub_enabled", True) and config.get("membership_channels")
    )
    clawback_count = 0
    clawback_amount = 0.0

    for ref_doc in active_refs:
        referred_id = int(ref_doc["referred_id"])
        referred_user = db.get_user(referred_id)
        is_bad = bool(referred_user and referred_user.get("is_banned"))
        if not is_bad and check_fsub:
            unjoined, admin_errs = await verify_membership_for_user(
                db, tg, referred_id, config
            )
            if not admin_errs and unjoined:
                is_bad = True

        if not is_bad:
            continue

        bonus_amt = float(ref_doc.get("bonus_awarded") or config.get("ref_bonus", 5.0))
        if db.clawback_referral(referrer_id, referred_id, bonus_amt):
            clawback_count += 1
            clawback_amount += bonus_amt

    if clawback_count > 0:
        coin_name = escape_html(config.get("coin_name") or "PTS")
        from app.db import utc_now

        ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
        db.add_user_history(
            referrer_id,
            f"➖ Referral Clawback ({clawback_count}): <u>{format_num(clawback_amount)} {coin_name}</u> {ts}",
        )
        await tg.send_message(
            referrer_id,
            render_dynamic_text(
                config,
                "txt_clawback_notice",
                clawback_count=clawback_count,
                amount=format_num(clawback_amount),
            ),
            parse_mode="HTML",
        )

    return clawback_count, round(clawback_amount, 4)


def parse_channel_or_group_line(
    raw_line: str,
) -> tuple[dict[str, str] | None, str | None]:
    """Parse one channel/group link or ID line into {chat_id, invite_link} or error."""
    line = raw_line.strip()
    if not line:
        return None, None

    # Support optional "<chat_id> <invite_link>" or "<chat_id> | <invite_link>"
    tokens = [t.strip() for t in re.split(r"[\s|]+", line) if t.strip()]
    first = tokens[0]
    invite_link = tokens[1] if len(tokens) > 1 and "t.me/" in tokens[1].lower() else ""

    # Private invite link alone without numeric chat ID cannot be resolved by Bot API
    if re.match(r"^(?:https?://)?t\.me/(?:\+|joinchat/)", first, flags=re.IGNORECASE):
        return (
            None,
            "Invite link alone cannot be resolved; provide numeric Chat ID first (e.g. -1001234567890 https://t.me/+...)",
        )

    # https://t.me/<username> or t.me/<username>
    pub_url = re.match(
        r"^(?:https?://)?(?:www\.)?t\.me/([A-Za-z][A-Za-z0-9_]{3,31})/?$",
        first,
        flags=re.IGNORECASE,
    )
    if pub_url:
        uname = pub_url.group(1)
        if uname.lower() == "c":
            return None, "Invalid link: use public @username or numeric Chat ID (-100...)"
        return {"chat_id": f"@{uname}", "invite_link": invite_link}, None

    # @username
    if re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{3,31}", first):
        return {"chat_id": first, "invite_link": invite_link}, None

    # Numeric chat ID (-1001234567890 or -123456789)
    if re.fullmatch(r"-\d{5,20}", first):
        return {"chat_id": first, "invite_link": invite_link}, None

    return None, "Invalid channel/group link or Chat ID format"


async def inspect_channel_bot_permissions(
    tg: TelegramClient,
    chat_id: str,
    bot_id: int,
    *,
    invite_link: str = "",
    title_override: str = "",
    kind_override: str = "",
) -> dict[str, Any]:
    """Verify chat accessibility, bot membership, and admin rights for a channel/group."""
    target = _tg_chat_ref(chat_id)
    chat_res = await tg.get_chat(target)
    if not chat_res.get("ok"):
        desc = str(chat_res.get("description") or "Chat not found or inaccessible")
        return {
            "ok": False,
            "chat_id": chat_id,
            "title": title_override or chat_id,
            "reason": f"Inaccessible / invalid: {desc}",
        }

    chat_obj = chat_res.get("result") or {}
    chat_type = str(chat_obj.get("type") or "").lower()
    if chat_type and chat_type not in {"channel", "group", "supergroup"}:
        return {
            "ok": False,
            "chat_id": chat_id,
            "title": title_override or chat_id,
            "reason": f"Unsupported chat type: {chat_type}",
        }

    username = str(chat_obj.get("username") or "").strip()
    is_public = bool(username or chat_id.startswith("@"))
    is_group = chat_type in {"group", "supergroup"}
    inferred_kind = (
        ("public_group" if is_public else "private_group")
        if is_group
        else ("public_channel" if is_public else "private_channel")
    )
    final_kind = kind_override or inferred_kind
    final_title = (
        title_override
        or str(chat_obj.get("title") or "").strip()
        or (f"@{username}" if username else chat_id)
    )
    final_invite = invite_link or str(chat_obj.get("invite_link") or "").strip()

    member_res = await tg.get_chat_member(target, bot_id)
    if not member_res.get("ok"):
        desc = str(member_res.get("description") or "Bot is not a member")
        return {
            "ok": False,
            "chat_id": chat_id,
            "title": final_title,
            "kind": final_kind,
            "reason": f"Not accessible: {desc}",
        }

    member = member_res.get("result") or {}
    status = str(member.get("status") or "").lower()
    if status in {"left", "kicked", ""}:
        return {
            "ok": False,
            "chat_id": chat_id,
            "title": final_title,
            "kind": final_kind,
            "reason": "Bot is not a member of this chat",
        }
    if status not in {"administrator", "creator"}:
        return {
            "ok": False,
            "chat_id": chat_id,
            "title": final_title,
            "kind": final_kind,
            "reason": f"Bot lacks administrator rights (current status: {status})",
        }

    if not is_public and not final_invite and status == "administrator":
        if member.get("can_invite_users") is False:
            return {
                "ok": False,
                "chat_id": chat_id,
                "title": final_title,
                "kind": final_kind,
                "reason": "Bot lacks 'Invite Users via Link' permission for private chat",
            }

    return {
        "ok": True,
        "chat_id": chat_id,
        "title": final_title,
        "kind": final_kind,
        "status": status,
        "reason": "Admin permissions verified",
        "entry": {
            "chat_id": chat_id,
            "title": final_title,
            "invite_link": final_invite,
            "kind": final_kind,
        },
    }


async def bulk_add_channels_and_groups(
    db: BotDatabase, tg: TelegramClient, raw_lines: str
) -> dict[str, Any]:
    """Parse, deduplicate, and verify bot admin permissions for bulk channel/group links."""
    me_res = await tg.get_me()
    bot_id = int(((me_res.get("result") or {}).get("id")) or 0)
    if not me_res.get("ok") or not bot_id:
        return {
            "ok": False,
            "error": "Unable to resolve bot identity via Telegram getMe.",
            "added": [],
            "results": [],
        }

    config = db.get_bot_config()
    existing = normalize_membership_channels(config.get("membership_channels") or [])
    existing_ids = {e["chat_id"].lower() for e in existing}

    results: list[dict[str, Any]] = []
    added: list[dict[str, str]] = []

    for raw_line in (raw_lines or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue

        parsed, err = parse_channel_or_group_line(line)
        if err or parsed is None:
            results.append(
                {
                    "input": line,
                    "ok": False,
                    "status": "invalid",
                    "reason": err or "Invalid link",
                }
            )
            continue

        cid = parsed["chat_id"]
        if cid.lower() in existing_ids:
            results.append(
                {
                    "input": line,
                    "chat_id": cid,
                    "ok": False,
                    "status": "duplicate",
                    "reason": "Already registered (duplicate skipped)",
                }
            )
            continue

        inspected = await inspect_channel_bot_permissions(
            tg,
            cid,
            bot_id,
            invite_link=parsed.get("invite_link", ""),
        )
        if not inspected.get("ok"):
            results.append(
                {
                    "input": line,
                    "chat_id": cid,
                    "title": inspected.get("title", cid),
                    "ok": False,
                    "status": "failed",
                    "reason": inspected.get("reason", "Permission check failed"),
                }
            )
            continue

        entry = inspected["entry"]
        existing.append(entry)
        existing_ids.add(cid.lower())
        added.append(entry)
        results.append(
            {
                "input": line,
                "chat_id": entry["chat_id"],
                "title": entry["title"],
                "kind": entry["kind"],
                "ok": True,
                "status": "added",
                "reason": inspected.get("reason", "Added"),
            }
        )

    if added:
        db.update_bot_config({"membership_channels": existing, "required_channel": ""})

    return {
        "ok": True,
        "added": added,
        "added_count": len(added),
        "results": results,
        "membership_channels": existing,
    }


async def check_all_registered_channels(
    db: BotDatabase, tg: TelegramClient
) -> dict[str, Any]:
    """Check membership and admin permissions for all registered Force-Sub channels/groups."""
    config = db.get_bot_config()
    entries = normalize_membership_channels(config.get("membership_channels") or [])
    if not entries:
        return {"ok": True, "total": 0, "valid": [], "invalid": [], "results": []}

    me_res = await tg.get_me()
    bot_id = int(((me_res.get("result") or {}).get("id")) or 0)
    if not me_res.get("ok") or not bot_id:
        return {
            "ok": False,
            "error": "Unable to resolve bot identity via Telegram getMe.",
            "total": len(entries),
            "valid": [],
            "invalid": [],
            "results": [],
        }

    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    seen_targets: dict[str, dict[str, Any]] = {}

    for entry in entries:
        key = entry["chat_id"].lower()
        if key in seen_targets:
            inspected = seen_targets[key]
        else:
            inspected = await inspect_channel_bot_permissions(
                tg,
                entry["chat_id"],
                bot_id,
                invite_link=entry.get("invite_link", ""),
                title_override=entry.get("title", ""),
                kind_override=entry.get("kind", ""),
            )
            seen_targets[key] = inspected

        item = {
            "chat_id": entry["chat_id"],
            "title": inspected.get("title") or entry["title"],
            "kind": inspected.get("kind") or entry["kind"],
            "ok": bool(inspected.get("ok")),
            "reason": inspected.get("reason", ""),
        }
        results.append(item)
        if item["ok"]:
            valid.append(item)
        else:
            invalid.append(item)

    return {
        "ok": True,
        "total": len(entries),
        "valid": valid,
        "invalid": invalid,
        "results": results,
    }
