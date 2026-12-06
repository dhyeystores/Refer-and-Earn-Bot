"""Central update router for Telegram messages, callbacks, and reply states."""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings
from app.db import BotDatabase
from app.handlers import admin, support, user, wallet
from app.handlers.common import BotContext, check_required_channel, escape_html
from app.telegram import TelegramClient

logger = logging.getLogger(__name__)

_CALLBACK_ALIASES = {
    "✅ withdraw balance": "/withdraw",
}

_COMMAND_ALIASES = {
    "/contact": "/report",
    "/webadmin": "/panel",
}


def _parse_command(raw_text: str) -> tuple[str, str]:
    """Split a command string into (normalized_command, args_string)."""
    stripped = raw_text.strip()
    if not stripped:
        return "", ""

    lower = stripped.lower()
    if lower in _CALLBACK_ALIASES:
        return _CALLBACK_ALIASES[lower], ""

    parts = stripped.split(maxsplit=1)
    cmd = parts[0]
    args = parts[1] if len(parts) > 1 else ""
    if cmd.startswith("/") and "@" in cmd:
        cmd = cmd.split("@", 1)[0]
    cmd_lower = cmd.lower()
    return _COMMAND_ALIASES.get(cmd_lower, cmd_lower), args


async def cleanup_due_deletes(db: BotDatabase, tg: TelegramClient) -> int:
    """Delete any expired protected messages recorded in pending_deletes."""
    due = db.pop_due_deletes()
    deleted = 0
    for item in due:
        chat_id = item.get("chat_id")
        message_id = item.get("message_id")
        if chat_id is not None and message_id is not None:
            await tg.delete_message(chat_id, int(message_id))
            db.remove_pending_delete(int(chat_id), int(message_id))
            deleted += 1
    return deleted


async def _notify_owner_error(ctx: BotContext, exc: Exception) -> None:
    """Alert the owner on unhandled exceptions if enabled in dynamic settings."""
    logger.exception("Unhandled error while processing update for user %s", ctx.user_id)
    config = ctx.db.get_bot_config()
    sticker_id = str(config.get("error_sticker_id") or "").strip()
    if sticker_id:
        await ctx.tg.send_sticker(ctx.chat_id, sticker_id)

    if not ctx.settings.owner_id or not config.get("notify_owner_errors", True):
        return

    if ctx.username:
        user_ref = f"@{escape_html(ctx.username)}"
    else:
        user_ref = f'<a href="tg://user?id={ctx.user_id}">{escape_html(ctx.first_name)}</a>'

    await ctx.tg.send_message(
        ctx.settings.owner_id,
        (
            "👋 <b>Hey Owner.</b>\n"
            f"🙃 {user_ref} Got Error In This Bot.\n"
            f"➡️ <i>{escape_html(type(exc).__name__)}: {escape_html(str(exc))}</i>"
        ),
        parse_mode="HTML",
    )


async def _dispatch_pending_state(ctx: BotContext, state: dict[str, Any]) -> None:
    """Route a user's follow-up message based on their persisted pending_state."""
    cmd = str(state.get("command", ""))
    ctx.db.set_user_state(ctx.user_id, None)

    state_handlers = {
        "/wallet": lambda: wallet.handle_wallet_reply(ctx),
        "/report": lambda: support.handle_report_reply(ctx),
        "/reply_2": lambda: support.handle_reply_2(ctx, state),
        "/AddAdmin": lambda: admin.handle_add_admin_reply(ctx),
        "/RemoveAdmin": lambda: admin.handle_remove_admin_reply(ctx),
        "/ban": lambda: admin.handle_ban_reply(ctx),
        "/unban": lambda: admin.handle_unban_reply(ctx),
        "/ChangeBal": lambda: admin.handle_change_bal_target_reply(ctx),
        "Change2": lambda: admin.handle_change2_reply(ctx, state),
        "/contactuser": lambda: admin.handle_contact_user_target_reply(ctx),
        "/dmuser": lambda: admin.handle_dmuser_reply(ctx, state),
        "/FindUserBal": lambda: admin.handle_find_user_bal_reply(ctx),
        "/ChangeBonus": lambda: admin.handle_change_bonus_reply(ctx),
        "/ReferBonus": lambda: admin.handle_refer_bonus_reply(ctx),
        "/MinWith": lambda: admin.handle_min_with_reply(ctx),
    }

    handler = state_handlers.get(cmd)
    if handler:
        await handler()


async def _dispatch_command(ctx: BotContext, cmd: str, is_new: bool) -> bool:
    """Dispatch a slash command or callback command; returns True if matched."""
    command_map = {
        "/start": lambda: user.handle_start(ctx, is_new),
        "/help": lambda: user.handle_help(ctx),
        "/menu": lambda: user.handle_menu(ctx),
        "/checkrefs": lambda: user.handle_checkrefs(ctx),
        "/getvideo": lambda: user.handle_getvideo(ctx),
        "/bonus": lambda: user.handle_bonus(ctx),
        "/balance": lambda: wallet.handle_balance(ctx),
        "/setwallet": lambda: wallet.handle_setwallet(ctx),
        "/wallet": lambda: wallet.handle_wallet_prompt(ctx),
        "/withdraw": lambda: wallet.handle_withdraw(ctx),
        "/report": lambda: support.handle_report_prompt(ctx),
        "/reply": lambda: support.handle_reply_command(ctx),
        "/stats": lambda: support.handle_stats(ctx),
        "/admin": lambda: admin.handle_admin_panel(ctx),
        "/panel": lambda: admin.handle_web_panel_link(ctx),
        "/iamadmin": lambda: admin.handle_iamadmin(ctx),
        "/addadmin": lambda: admin.handle_add_admin_prompt(ctx),
        "/removeadmin": lambda: admin.handle_remove_admin_prompt(ctx),
        "/ban": lambda: admin.handle_ban_prompt(ctx),
        "/unban": lambda: admin.handle_unban_prompt(ctx),
        "/changebal": lambda: admin.handle_change_bal_prompt(ctx),
        "/contactuser": lambda: admin.handle_contact_user_prompt(ctx),
        "/finduserbal": lambda: admin.handle_find_user_bal_prompt(ctx),
        "/changebonus": lambda: admin.handle_change_bonus_prompt(ctx),
        "/referbonus": lambda: admin.handle_refer_bonus_prompt(ctx),
        "/minwith": lambda: admin.handle_min_with_prompt(ctx),
        "/pending": lambda: admin.handle_pending(ctx),
        "/approve": lambda: admin.handle_approve(ctx),
        "/decline": lambda: admin.handle_decline(ctx),
        "/broadcast": lambda: admin.handle_broadcast(ctx),
        "/clone": lambda: admin.handle_clone(ctx),
    }

    handler = command_map.get(cmd)
    if handler is None:
        return False
    await handler()
    return True


async def process_update(
    update: dict[str, Any],
    db: BotDatabase,
    tg: TelegramClient,
    settings: Settings,
    public_base_url: str = "",
) -> None:
    """Process a single Telegram Update payload."""
    callback = update.get("callback_query")
    message = update.get("message")

    is_callback = callback is not None
    if callback is not None:
        cq_id = callback.get("id")
        if cq_id:
            await tg.answer_callback_query(str(cq_id))
        sender = callback.get("from") or {}
        cb_msg = callback.get("message") or {}
        chat_id = (cb_msg.get("chat") or {}).get("id") or sender.get("id")
        message_id = cb_msg.get("message_id")
        raw_text = str(callback.get("data") or "")
        reply_to_message = None
    elif message is not None:
        sender = message.get("from") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        raw_text = str(message.get("text") or message.get("caption") or "")
        reply_to_message = message.get("reply_to_message")
    else:
        return

    user_id = sender.get("id")
    if not user_id or not chat_id or sender.get("is_bot"):
        return

    first_name = str(sender.get("first_name") or "User")
    username = sender.get("username")

    user_doc, is_new = db.upsert_user(
        telegram_id=int(user_id),
        first_name=first_name,
        username=username,
        increment_request=True,
    )
    db.increment_stats(requests_inc=1, message_length_inc=len(raw_text))

    cmd, args = _parse_command(raw_text)
    ctx = BotContext(
        chat_id=int(chat_id),
        user_id=int(user_id),
        first_name=first_name,
        username=username,
        message_id=int(message_id) if message_id is not None else None,
        text=raw_text,
        args=args,
        reply_to_message=reply_to_message,
        is_callback=is_callback,
        user_doc=user_doc,
        db=db,
        tg=tg,
        settings=settings,
        public_base_url=public_base_url,
    )

    try:
        is_admin = db.is_user_admin(ctx.user_id)
        if user_doc.get("is_banned") and not is_admin:
            await tg.send_message(ctx.chat_id, "⛔ You are banned from using this bot.")
            return

        config = db.get_bot_config()
        if config.get("maintenance_mode") and not is_admin:
            maint_msg = str(
                config.get("maintenance_message")
                or "🛠️ Bot is currently under maintenance. Please check back later!"
            )
            await tg.send_message(ctx.chat_id, maint_msg)
            return

        if not is_callback and (
            raw_text.strip() == "⛔ Cancel" or cmd == "/cancel"
        ):
            if user_doc.get("pending_state"):
                db.set_user_state(ctx.user_id, None)
            await tg.send_message(
                ctx.chat_id,
                "❌ Cancelled.",
                reply_markup={"remove_keyboard": True},
            )
            return

        pending_state = user_doc.get("pending_state")
        if not is_callback and pending_state and not cmd.startswith("/"):
            await _dispatch_pending_state(ctx, pending_state)
            return

        if not is_callback and pending_state and cmd.startswith("/"):
            db.set_user_state(ctx.user_id, None)

        if cmd and cmd != "/start" and not is_admin:
            if not await check_required_channel(ctx, config):
                return

        if cmd:
            if cmd == "/start" and not is_admin:
                if not await check_required_channel(ctx, config):
                    return
            await _dispatch_command(ctx, cmd, is_new)
    except Exception as exc:
        await _notify_owner_error(ctx, exc)
