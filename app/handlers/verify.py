"""Anti-fake-user verification handlers: Captcha, Phone Contact, and Web IP check."""

from __future__ import annotations

import re
import secrets
from typing import Any

from app.auth import create_ip_verify_token
from app.handlers.common import BotContext, render_dynamic_text, reply_keyboard

_CAPTCHA_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _nickname_valid(
    first_name: str | None, last_name: str | None, min_len: int
) -> bool:
    """Validate Telegram display name/nickname length and alphanumeric characters."""
    nick = f"{first_name or ''} {last_name or ''}".strip()
    if len(nick) < max(1, int(min_len)):
        return False
    return any(ch.isalnum() for ch in nick)


async def evaluate_account_profile(
    ctx: BotContext, config: dict[str, Any]
) -> tuple[bool, list[str]]:
    """Check user's avatar, @username, and nickname against enabled profile rules."""
    req_avatar = bool(config.get("verify_avatar_enabled", True))
    req_username = bool(config.get("verify_username_enabled", True))
    req_nickname = bool(config.get("verify_nickname_enabled", True))
    min_nick_len = max(1, int(config.get("verify_nickname_min_length", 2) or 2))

    if not (req_avatar or req_username or req_nickname):
        return True, []

    lines: list[str] = []
    all_ok = True
    has_avatar: bool | None = None

    if req_avatar:
        res = await ctx.tg.get_user_profile_photos(ctx.user_id, limit=1)
        total = (
            int((res.get("result") or {}).get("total_count") or 0)
            if res.get("ok")
            else 0
        )
        has_avatar = total >= 1
        if not has_avatar:
            all_ok = False
        lines.append(
            f"{'✅' if has_avatar else '❌'} <b>Profile Photo (Avatar)</b>"
        )

    if req_username:
        has_username = bool((ctx.username or "").strip())
        if not has_username:
            all_ok = False
        lines.append(
            f"{'✅' if has_username else '❌'} <b>Telegram @Username</b>"
        )

    if req_nickname:
        has_nick = _nickname_valid(ctx.first_name, ctx.last_name, min_nick_len)
        if not has_nick:
            all_ok = False
        lines.append(
            f"{'✅' if has_nick else '❌'} <b>Valid Nickname</b> (min {min_nick_len} chars)"
        )

    ctx.db.update_profile_verification(
        ctx.user_id,
        profile_verified=all_ok,
        has_avatar=has_avatar,
    )
    return all_ok, lines


async def check_account_profile(
    ctx: BotContext, config: dict[str, Any] | None = None
) -> bool:
    """Block non-admin access if required avatar, username, or nickname is missing."""
    if ctx.db.is_user_admin(ctx.user_id):
        return True

    cfg = config or ctx.db.get_bot_config()
    ok, lines = await evaluate_account_profile(ctx, cfg)
    if ok:
        return True

    msg = render_dynamic_text(
        cfg,
        "txt_verify_profile_blocked",
        ctx=ctx,
        profile_checks="\n".join(lines),
    )
    markup = reply_keyboard([["✅ Check Profile"]])
    await ctx.tg.send_message(
        ctx.chat_id, msg, parse_mode="HTML", reply_markup=markup
    )
    return False


async def handle_check_profile(ctx: BotContext) -> None:
    """Re-verify avatar, username, and nickname when user taps '✅ Check Profile'."""
    config = ctx.db.get_bot_config()
    ok, _ = await evaluate_account_profile(ctx, config)
    if not ok:
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(
                ctx.callback_query_id,
                "Please set your required Profile Photo / @Username / Nickname first.",
                show_alert=True,
            )
        else:
            await check_account_profile(ctx, config)
        return

    if ctx.callback_query_id:
        await ctx.tg.answer_callback_query(ctx.callback_query_id)
    if ctx.message_id:
        await ctx.tg.delete_message(ctx.chat_id, ctx.message_id)

    from app.handlers.common import check_required_channel
    from app.handlers.user import (
        award_welcome_bonus_if_eligible,
        finalize_pending_referral_and_notify,
        handle_home_menu,
    )

    await award_welcome_bonus_if_eligible(ctx, config)
    if not await check_required_channel(ctx, config):
        return
    if not await run_verification_gate(ctx, config):
        return

    await handle_home_menu(ctx, show_welcome=True)
    await finalize_pending_referral_and_notify(ctx, config)


def generate_captcha_code(length: int = 6) -> str:
    """Generate a readable alphanumeric Captcha code without ambiguous chars."""
    return "".join(secrets.choice(_CAPTCHA_ALPHABET) for _ in range(length))


def _verification_step_footer(
    cfg: dict[str, Any], current_step: str
) -> str:
    """Build a concise progress label when multiple verification modes are active."""
    active: list[str] = []
    if cfg.get("verify_captcha_enabled"):
        active.append("captcha")
    if cfg.get("verify_phone_enabled"):
        active.append("phone")
    if cfg.get("verify_ip_enabled"):
        active.append("ip")
    if len(active) <= 1 or current_step not in active:
        return ""
    idx = active.index(current_step) + 1
    labels = {"captcha": "Captcha", "phone": "Phone", "ip": "Web IP"}
    flow = " → ".join(labels[s] for s in active)
    return f"\n\n<i>Step {idx}/{len(active)} ({flow})</i>"


async def _send_captcha_prompt(
    ctx: BotContext, config: dict[str, Any], key: str, *, edit: bool = False
) -> None:
    code = generate_captcha_code()
    ctx.db.set_user_state(
        ctx.user_id, {"command": "/verifyCaptcha", "code": code}
    )
    txt = render_dynamic_text(config, key, ctx=ctx, captcha_code=code)
    txt += _verification_step_footer(config, "captcha")
    markup = reply_keyboard([["🔄 New Code"]])
    await ctx.tg.send_message(
        ctx.chat_id, txt, parse_mode="HTML", reply_markup=markup
    )


async def _send_phone_prompt(ctx: BotContext, config: dict[str, Any]) -> None:
    ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
    txt = render_dynamic_text(config, "txt_verify_phone", ctx=ctx)
    txt += _verification_step_footer(config, "phone")
    await ctx.tg.send_message(
        ctx.chat_id,
        txt,
        parse_mode="HTML",
        reply_markup={
            "keyboard": [[{"text": "📱 Share Phone Number", "request_contact": True}]],
            "resize_keyboard": True,
            "one_time_keyboard": True,
        },
    )


async def _send_ip_prompt(ctx: BotContext, config: dict[str, Any]) -> None:
    base_url = ctx.public_base_url or str(config.get("public_base_url") or "").rstrip("/")
    token = create_ip_verify_token(
        ctx.db, ctx.settings, ctx.user_id, ctx.chat_id
    )
    buttons: list[list[dict[str, str]]] = []
    if base_url:
        verify_url = f"{base_url}/verify-ip?token={token}"
        buttons.append([{"text": "🌐 Verify Connection", "url": verify_url}])
    buttons.append([{"text": "✅ Check", "callback_data": "/checkVerify"}])

    txt = render_dynamic_text(config, "txt_verify_ip", ctx=ctx)
    txt += _verification_step_footer(config, "ip")
    await ctx.tg.send_message(
        ctx.chat_id,
        txt,
        parse_mode="HTML",
        reply_markup={"inline_keyboard": buttons},
    )


async def send_admin_ip_verify_prompt_if_needed(
    ctx: BotContext, config: dict[str, Any] | None = None
) -> None:
    """Send a non-blocking IP verification link to unverified admins when IP check is on."""
    if not ctx.db.is_user_admin(ctx.user_id):
        return
    cfg = config or ctx.db.get_bot_config()
    if not cfg.get("verify_ip_enabled"):
        return
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    if user.get("ip_verified"):
        return

    base_url = ctx.public_base_url or str(cfg.get("public_base_url") or "").rstrip("/")
    token = create_ip_verify_token(
        ctx.db, ctx.settings, ctx.user_id, ctx.chat_id
    )
    buttons: list[list[dict[str, str]]] = []
    if base_url:
        verify_url = f"{base_url}/verify-ip?token={token}"
        buttons.append([{"text": "🌐 Verify Admin IP", "url": verify_url}])
    if not buttons:
        return
    await ctx.tg.send_message(
        ctx.chat_id,
        "🛡️ <b>Admin IP Check</b>\n\nTap below to verify and record your IP &amp; region (admins are never blocked).",
        parse_mode="HTML",
        reply_markup={"inline_keyboard": buttons},
    )


async def run_verification_gate(
    ctx: BotContext, config: dict[str, Any] | None = None
) -> bool:
    """Enforce enabled Captcha, Phone, and IP checks; returns True if all passed."""
    if ctx.db.is_user_admin(ctx.user_id):
        return True

    cfg = config or ctx.db.get_bot_config()
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    ctx.user_doc = user

    if cfg.get("verify_captcha_enabled") and not user.get("captcha_verified"):
        await _send_captcha_prompt(ctx, cfg, "txt_verify_captcha")
        return False

    if cfg.get("verify_phone_enabled") and not user.get("phone_verified"):
        await _send_phone_prompt(ctx, cfg)
        return False

    if cfg.get("verify_ip_enabled") and not user.get("ip_verified"):
        await _send_ip_prompt(ctx, cfg)
        return False

    return True


async def complete_verification_flow(ctx: BotContext) -> None:
    """Proceed to next verification step, or finish onboarding and credit referral."""
    config = ctx.db.get_bot_config()
    if not await check_account_profile(ctx, config):
        return
    from app.handlers.common import check_required_channel

    if not await check_required_channel(ctx, config):
        return
    if not await run_verification_gate(ctx, config):
        return

    from app.handlers.user import finalize_pending_referral_and_notify, handle_home_menu

    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_verify_passed", ctx=ctx),
        parse_mode="HTML",
        reply_markup={"remove_keyboard": True},
    )
    await handle_home_menu(ctx, show_welcome=True)
    await finalize_pending_referral_and_notify(ctx, config)


async def handle_new_captcha(ctx: BotContext) -> None:
    """Generate and display a fresh Captcha code."""
    config = ctx.db.get_bot_config()
    await _send_captcha_prompt(
        ctx, config, "txt_verify_captcha", edit=bool(ctx.is_callback and ctx.message_id)
    )


async def handle_captcha_reply(ctx: BotContext, state: dict[str, Any]) -> None:
    """Verify the user's typed Captcha code."""
    config = ctx.db.get_bot_config()
    expected = str(state.get("code") or "").strip().upper()
    provided = ctx.text.strip().upper()

    if not expected or provided != expected:
        await _send_captcha_prompt(ctx, config, "txt_verify_captcha_wrong")
        return

    ctx.db.mark_captcha_verified(ctx.user_id)
    ctx.user_doc = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    await complete_verification_flow(ctx)


async def handle_phone_reply(ctx: BotContext) -> None:
    """Verify the user's shared Telegram contact phone number."""
    config = ctx.db.get_bot_config()
    contact = ctx.contact
    if not contact or int(contact.get("user_id") or 0) != ctx.user_id:
        ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_verify_phone_invalid", ctx=ctx),
            parse_mode="HTML",
        )
        return

    digits = re.sub(r"\D", "", str(contact.get("phone_number") or ""))
    if not digits:
        ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_verify_phone_invalid", ctx=ctx),
            parse_mode="HTML",
        )
        return

    allowed_raw = str(config.get("verify_phone_allowed_prefixes") or "").strip()
    if allowed_raw:
        prefixes = [
            re.sub(r"\D", "", p.strip())
            for p in allowed_raw.split(",")
            if re.sub(r"\D", "", p.strip())
        ]
        if prefixes and not any(digits.startswith(p) for p in prefixes):
            ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_verify_phone_country", ctx=ctx),
                parse_mode="HTML",
            )
            return

    blocked_raw = str(config.get("verify_phone_blocked_prefixes") or "").strip()
    if blocked_raw:
        blocked = [
            re.sub(r"\D", "", p.strip())
            for p in blocked_raw.split(",")
            if re.sub(r"\D", "", p.strip())
        ]
        if blocked and any(digits.startswith(p) for p in blocked):
            ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_verify_phone_country", ctx=ctx),
                parse_mode="HTML",
            )
            return

    normalized = f"+{digits}"
    if config.get("verify_phone_block_duplicates", True):
        other = ctx.db.find_other_user_by_phone(normalized, ctx.user_id)
        if other:
            ctx.db.set_user_state(ctx.user_id, {"command": "/verifyPhone"})
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_verify_phone_duplicate", ctx=ctx),
                parse_mode="HTML",
            )
            return

    ctx.db.mark_phone_verified(ctx.user_id, normalized)
    ctx.user_doc = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    await complete_verification_flow(ctx)


async def handle_check_verify(ctx: BotContext) -> None:
    """Check if web IP verification has completed when user taps '✅ Check'."""
    config = ctx.db.get_bot_config()
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    ctx.user_doc = user

    if config.get("verify_ip_enabled") and not user.get("ip_verified"):
        pending_msg = render_dynamic_text(config, "txt_verify_ip_pending", ctx=ctx)
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(
                ctx.callback_query_id,
                pending_msg,
                show_alert=True,
            )
        else:
            await ctx.tg.send_message(ctx.chat_id, pending_msg)
        return

    if ctx.callback_query_id:
        await ctx.tg.answer_callback_query(ctx.callback_query_id)
    if ctx.message_id:
        await ctx.tg.delete_message(ctx.chat_id, ctx.message_id)
    await complete_verification_flow(ctx)
