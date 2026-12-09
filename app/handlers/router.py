"""Central update router supporting dynamic reply-keyboard buttons, callbacks, and states."""

from __future__ import annotations

import logging
from typing import Any

from app.config import DEFAULT_COMMAND_TEXTS, Settings
from app.db import BotDatabase
from app.handlers import admin, engage, support, user, verify, wallet
from app.handlers.common import (
    BotContext,
    build_main_reply_keyboard,
    check_required_channel,
    escape_html,
    render_dynamic_text,
)
from app.telegram import TelegramClient

logger = logging.getLogger(__name__)

_CALLBACK_ALIASES = {
    "✅ withdraw balance": "/withdraw",
}

_COMMAND_ALIASES = {
    "/balance": "/profile",
    "/menu": "/referral",
    "/homemenu": "/homeMenu",
    "/checkreferrallist": "/checkReferralList",
    "/checkhistory": "/checkHistory",
    "/confirmwithdraw": "/confirmWithdraw",
    "/cancelwithdraw": "/cancelWithdraw",
    "/contact": "/support",
    "/report": "/support",
    "/faqs": "/FAQs",
    "/webadmin": "/panel",
    "/leaderboard": "/top",
    "/claimtask": "/claimTask",
    "/checkprofile": "/checkProfile",
    "/verifysettings": "/verifySettings",
    "/toggleverify": "/toggleVerify",
}


def _parse_command(raw_text: str, config: dict[str, Any]) -> tuple[str, str]:
    """Resolve slash commands, callbacks, and dynamic reply-keyboard button labels."""
    stripped = raw_text.strip()
    if not stripped:
        return "", ""

    lower = stripped.lower()
    if lower in _CALLBACK_ALIASES:
        return _CALLBACK_ALIASES[lower], ""

    texts = config.get("texts") if isinstance(config.get("texts"), dict) else {}
    coin_name = str(config.get("coin_name") or "PTS").strip().lower()
    button_map = {
        str(texts.get("btn_profile") or DEFAULT_COMMAND_TEXTS["btn_profile"]).strip().lower(): ("/profile", ""),
        str(texts.get("btn_bonus") or DEFAULT_COMMAND_TEXTS["btn_bonus"]).strip().lower(): ("/bonus", ""),
        str(texts.get("btn_referral") or DEFAULT_COMMAND_TEXTS["btn_referral"]).strip().lower(): ("/referral", ""),
        str(texts.get("btn_withdraw") or DEFAULT_COMMAND_TEXTS["btn_withdraw"]).strip().lower(): ("/withdraw", ""),
        str(texts.get("btn_support") or DEFAULT_COMMAND_TEXTS["btn_support"]).strip().lower(): ("/support", ""),
        str(texts.get("btn_statistics") or DEFAULT_COMMAND_TEXTS["btn_statistics"]).strip().lower(): ("/statistics", ""),
        str(texts.get("btn_leaderboard") or DEFAULT_COMMAND_TEXTS["btn_leaderboard"]).strip().lower(): ("/top", ""),
        str(texts.get("btn_tasks") or DEFAULT_COMMAND_TEXTS["btn_tasks"]).strip().lower(): ("/tasks", ""),
        str(texts.get("btn_redeem") or DEFAULT_COMMAND_TEXTS["btn_redeem"]).strip().lower(): ("/redeem", ""),
        str(texts.get("btn_admin_panel") or DEFAULT_COMMAND_TEXTS["btn_admin_panel"]).strip().lower(): ("/admin", ""),
        # Sub-menu & action Reply Keyboard labels
        "← menu": ("/homeMenu", ""),
        "← main menu": ("/homeMenu", ""),
        "💳 set wallet": ("/setwallet", ""),
        "💳 change wallet": ("/setwallet", ""),
        "🏦 set wallet address": ("/setwallet", ""),
        "🕒 activity": ("/checkHistory", ""),
        "👥 recent invites": ("/checkReferralList", ""),
        "🏆 leaderboard": ("/top", ""),
        "🔗 invite": ("/referral", ""),
        "💰 balance": ("/profile", ""),
        "💸 withdraw": ("/withdraw", ""),
        "🎬 video rewards": ("/getvideo", ""),
        "☑️ confirm withdrawal": ("/confirmWithdraw", ""),
        "❌ cancel withdrawal": ("/cancelWithdraw", ""),
        "❓ faqs": ("/FAQs", ""),
        "← back to support": ("/support", ""),
        "💬 support": ("/support", ""),
        "✅ check profile": ("/checkProfile", ""),
        "🔄 new code": ("/newcaptcha", ""),
        "🌐 open web admin panel": ("/panel", ""),
        "🛡️ verification settings": ("/verifySettings", ""),
        "📢 channels & groups": ("/channels", ""),
        "➕ bulk add channels / groups": ("/channels", "bulk"),
        "🔍 check all channels": ("/channels", "check"),
        "📋 list channels": ("/channels", "list"),
        "🗑 clear channels": ("/channels", "clear"),
        "⚠️ ban user": ("/ban", ""),
        "🔓 unban user": ("/unban", ""),
        f"🕹️ change {coin_name} balance": ("/ChangeBal", ""),
        "💼 check user wallet": ("/FindUserBal", ""),
        "📤 message user": ("/contactuser", ""),
        "🕒 pending withdrawals": ("/pending", ""),
        "🎁 update bonus": ("/ChangeBonus", ""),
        "📢 update refer bonus": ("/ReferBonus", ""),
        "💰 set min withdraw": ("/MinWith", ""),
        "➕ add admin": ("/AddAdmin", ""),
        "➖ remove admin": ("/RemoveAdmin", ""),
        "🛡️ enable all 3": ("/toggleVerify", "all_on"),
        "🔓 disable all 3": ("/toggleVerify", "all_off"),
        "⬅️ back to admin": ("/admin", ""),
    }
    if lower in button_map:
        return button_map[lower]

    toggle_prefixes = {
        "🖼 avatar:": "avatar",
        "🆔 @username:": "username",
        "🏷 nickname:": "nickname",
        "1️⃣ captcha:": "captcha",
        "2️⃣ phone:": "phone",
        "3️⃣ web ip:": "ip",
    }
    for prefix, arg_val in toggle_prefixes.items():
        if lower.startswith(prefix):
            return "/toggleVerify", arg_val

    if lower.startswith("✅ claim:"):
        task_title = stripped.split(":", 1)[1].strip()
        return "/claimTask", task_title

    faqs = list(config.get("faqs") or [])
    for idx, f in enumerate(faqs):
        if isinstance(f, dict) and lower == f"{idx + 1}. {str(f.get('question') or '').strip()}".lower():
            return "/FAQs", str(idx)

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
    """Log unhandled exceptions server-side without sending user/owner error spam."""
    logger.exception(
        "Unhandled error while processing update for user %s: %s", ctx.user_id, exc
    )


async def _dispatch_pending_state(ctx: BotContext, state: dict[str, Any]) -> None:
    """Route a user's follow-up message based on their persisted pending_state."""
    cmd = str(state.get("command", ""))
    ctx.db.set_user_state(ctx.user_id, None)

    state_handlers = {
        "/wallet": lambda: wallet.handle_wallet_reply(ctx),
        "/onWithdraw": lambda: wallet.handle_withdraw_amount_reply(ctx),
        "/redeem": lambda: engage.handle_redeem_reply(ctx),
        "/verifyCaptcha": lambda: verify.handle_captcha_reply(ctx, state),
        "/verifyPhone": lambda: verify.handle_phone_reply(ctx),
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
        "/channelsBulkAdd": lambda: admin.handle_channels_bulk_add_reply(ctx),
    }

    handler = state_handlers.get(cmd)
    if handler:
        await handler()


async def _dispatch_command(ctx: BotContext, cmd: str, is_new: bool) -> bool:
    """Dispatch a slash command, button label, or callback command."""
    is_edit = ctx.is_callback and ctx.args.strip() == "back"
    is_edit_support = ctx.is_callback and ctx.args.strip() == "edit"

    command_map = {
        "/start": lambda: user.handle_start(ctx, is_new),
        "/homeMenu": lambda: user.handle_home_menu(ctx, edit=is_edit),
        "/joined": lambda: user.handle_joined(ctx),
        "/checkProfile": lambda: verify.handle_check_profile(ctx),
        "/newcaptcha": lambda: verify.handle_new_captcha(ctx),
        "/checkverify": lambda: verify.handle_check_verify(ctx),
        "/help": lambda: user.handle_help(ctx),
        "/referral": lambda: user.handle_referral(ctx, edit=is_edit),
        "/checkReferralList": lambda: user.handle_check_referral_list(ctx),
        "/checkrefs": lambda: user.handle_checkrefs(ctx),
        "/getvideo": lambda: user.handle_getvideo(ctx),
        "/bonus": lambda: user.handle_bonus(ctx),
        "/top": lambda: engage.handle_leaderboard(ctx),
        "/redeem": lambda: engage.handle_redeem(ctx),
        "/tasks": lambda: engage.handle_tasks(ctx),
        "/claimTask": lambda: engage.handle_claim_task(ctx),
        "/profile": lambda: wallet.handle_profile(ctx, edit=is_edit),
        "/checkHistory": lambda: wallet.handle_check_history(ctx),
        "/setwallet": lambda: wallet.handle_setwallet(ctx),
        "/wallet": lambda: wallet.handle_wallet_prompt(ctx),
        "/withdraw": lambda: wallet.handle_withdraw(ctx),
        "/confirmWithdraw": lambda: wallet.handle_confirm_withdraw(ctx),
        "/cancelWithdraw": lambda: wallet.handle_cancel_withdraw(ctx),
        "/support": lambda: support.handle_report_prompt(ctx, edit=is_edit_support),
        "/FAQs": lambda: support.handle_faqs(ctx),
        "/reply": lambda: support.handle_reply_command(ctx),
        "/statistics": lambda: support.handle_statistics(ctx),
        "/stats": lambda: support.handle_stats(ctx),
        "/admin": lambda: admin.handle_admin_panel(ctx, edit=is_edit),
        "/channels": lambda: admin.handle_channels_menu(ctx),
        "/verifySettings": lambda: admin.handle_verify_settings(ctx),
        "/toggleVerify": lambda: admin.handle_toggle_verify(ctx),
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
    cq_id: str | None = None
    if callback is not None:
        cq_id = str(callback.get("id")) if callback.get("id") else None
        sender = callback.get("from") or {}
        cb_msg = callback.get("message") or {}
        chat_id = (cb_msg.get("chat") or {}).get("id") or sender.get("id")
        message_id = cb_msg.get("message_id")
        raw_text = str(callback.get("data") or "")
        reply_to_message = None
        contact = None
    elif message is not None:
        sender = message.get("from") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        raw_text = str(message.get("text") or message.get("caption") or "")
        reply_to_message = message.get("reply_to_message")
        contact = message.get("contact")
    else:
        return

    user_id = sender.get("id")
    if not user_id or not chat_id or sender.get("is_bot"):
        return

    first_name = str(sender.get("first_name") or "User")
    last_name = sender.get("last_name")
    username = sender.get("username")

    user_doc, is_new = db.upsert_user(
        telegram_id=int(user_id),
        first_name=first_name,
        username=username,
        last_name=last_name,
        increment_request=True,
    )
    db.increment_stats(requests_inc=1, message_length_inc=len(raw_text))

    config = db.get_bot_config()
    cmd, args = _parse_command(raw_text, config)
    ctx = BotContext(
        chat_id=int(chat_id),
        user_id=int(user_id),
        first_name=first_name,
        last_name=last_name,
        username=username,
        message_id=int(message_id) if message_id is not None else None,
        text=raw_text,
        args=args,
        reply_to_message=reply_to_message,
        contact=contact,
        is_callback=is_callback,
        callback_query_id=cq_id,
        user_doc=user_doc,
        db=db,
        tg=tg,
        settings=settings,
        public_base_url=public_base_url,
    )

    try:
        # /joined, /checkverify, and /checkProfile handle their own alert answerCallbackQuery.
        if cq_id and cmd not in {"/joined", "/checkverify", "/checkProfile"}:
            await tg.answer_callback_query(cq_id)

        is_admin = db.is_user_admin(ctx.user_id)
        if user_doc.get("is_banned") and not is_admin:
            await tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_banned", ctx=ctx),
                parse_mode="HTML",
            )
            return

        if config.get("maintenance_mode") and not is_admin:
            maint_msg = str(
                config.get("maintenance_message")
                or "🛠️ Bot is currently under maintenance. Please check back later!"
            )
            await tg.send_message(ctx.chat_id, maint_msg)
            return

        if not is_admin:
            allowed_rl = db.check_rate_limit(
                ctx.user_id,
                min_cooldown_seconds=float(config.get("rate_limit_cooldown_seconds", 0.0) or 0.0),
                max_per_minute=int(config.get("rate_limit_max_per_minute", 30) or 0),
            )
            if not allowed_rl:
                await tg.send_message(
                    ctx.chat_id,
                    render_dynamic_text(config, "txt_rate_limited", ctx=ctx),
                    parse_mode="HTML",
                )
                return

        pending_state = user_doc.get("pending_state")
        pending_cmd = str((pending_state or {}).get("command") or "")

        # Enforce profile check (avatar/username/nickname), mandatory channels &
        # verification for ALL users (old and new) before any command, state, or text.
        if not is_admin:
            if cmd not in {"/start", "/checkProfile"}:
                if not await verify.check_account_profile(ctx, config):
                    return

            if not is_callback and pending_cmd in {"/verifyCaptcha", "/verifyPhone"} and not cmd.startswith("/"):
                await _dispatch_pending_state(ctx, pending_state)
                return

            if cmd not in {"/start", "/checkProfile", "/joined", "/newcaptcha", "/checkverify"}:
                if not await check_required_channel(ctx, config):
                    return
                if not await verify.run_verification_gate(ctx, config):
                    return

        if not is_callback and (
            raw_text.strip() == "⛔ Cancel" or cmd == "/cancel"
        ):
            if pending_state:
                db.set_user_state(ctx.user_id, None)
            await tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_cancelled", ctx=ctx),
                parse_mode="HTML",
                reply_markup=build_main_reply_keyboard(config, is_admin),
            )
            return

        if not is_callback and pending_state and not cmd.startswith("/"):
            await _dispatch_pending_state(ctx, pending_state)
            return

        if not is_callback and pending_state and cmd.startswith("/"):
            if (
                cmd in {"/confirmWithdraw", "/cancelWithdraw"}
                and not ctx.args
                and pending_cmd == "/confirmWithdrawPending"
            ):
                ctx.args = str(pending_state.get("wid") or "")
            db.set_user_state(ctx.user_id, None)

        if cmd:
            await _dispatch_command(ctx, cmd, is_new)
    except Exception as exc:
        await _notify_owner_error(ctx, exc)
