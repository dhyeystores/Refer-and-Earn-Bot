"""Admin panel, Web Panel magic-link login, moderation, and payout commands."""

from __future__ import annotations

from app.auth import create_magic_login_token
from app.db import utc_now
from app.handlers.common import (
    BotContext,
    bulk_add_channels_and_groups,
    check_all_registered_channels,
    escape_html,
    format_inr,
    format_num,
    format_user_link,
    get_admin_log_target,
    get_bot_username,
    normalize_membership_channels,
    parse_float_arg,
    parse_int_arg,
    render_dynamic_text,
    reply_keyboard,
    require_admin,
    require_owner,
    resolve_log_target,
    run_referral_clawback_for_user,
)


async def handle_admin_panel(ctx: BotContext, edit: bool = False) -> None:
    """Display the Reply Keyboard admin control panel."""
    if not ctx.db.is_user_admin(ctx.user_id):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ You are not authorized to access the Admin Panel."
        )
        return

    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "PTS")

    markup = reply_keyboard(
        [
            ["🌐 Open Web Admin Panel", "🛡️ Verification Settings"],
            ["📢 Channels & Groups", "🕒 Pending Withdrawals"],
            ["⚠️ Ban User", "🔓 Unban User"],
            [f"🕹️ Change {coin_name} Balance", "💼 Check User Wallet"],
            ["📤 Message User", "🎁 Update Bonus"],
            ["📢 Update Refer Bonus", "💰 Set Min Withdraw"],
            ["➕ Add Admin", "➖ Remove Admin"],
            ["← Menu"],
        ]
    )
    text = (
        f'👋 Welcome <a href="tg://user?id={ctx.user_id}">{escape_html(ctx.first_name)}</a>\n\n'
        "🔒 You are in Admin Panel\n"
        "💡 Use <b>Open Web Admin Panel</b> to configure all bot texts, points, "
        "channels, FAQs, and payouts in one place."
    )
    await ctx.tg.send_message(
        ctx.chat_id, text, parse_mode="HTML", reply_markup=markup
    )


def _render_verify_settings_payload(config: dict) -> tuple[str, dict]:
    """Build text and Reply Keyboard for Verification & Profile Gate toggles."""
    def badge(flag: bool) -> str:
        return "✅ ON" if flag else "❌ OFF"

    av = bool(config.get("verify_avatar_enabled", True))
    un = bool(config.get("verify_username_enabled", True))
    nk = bool(config.get("verify_nickname_enabled", True))
    cap = bool(config.get("verify_captcha_enabled", False))
    ph = bool(config.get("verify_phone_enabled", False))
    ip = bool(config.get("verify_ip_enabled", False))

    text = (
        "🛡️ <b>Verification &amp; Profile Gate</b>\n\n"
        "Toggle <b>Account Profile</b> rules (no avatar/username = no entry) and "
        "anti-fake verification methods individually or all at once:\n\n"
        f"• Avatar Required: <b>{badge(av)}</b>\n"
        f"• @Username Required: <b>{badge(un)}</b>\n"
        f"• Valid Nickname Required: <b>{badge(nk)}</b>\n"
        f"• 1. Captcha Code: <b>{badge(cap)}</b>\n"
        f"• 2. Share Phone Number: <b>{badge(ph)}</b>\n"
        f"• 3. Web IP Check: <b>{badge(ip)}</b>"
    )
    markup = reply_keyboard(
        [
            [f"🖼 Avatar: {badge(av)}", f"🆔 @Username: {badge(un)}"],
            [f"🏷 Nickname: {badge(nk)}"],
            [f"1️⃣ Captcha: {badge(cap)}", f"2️⃣ Phone: {badge(ph)}"],
            [f"3️⃣ Web IP: {badge(ip)}"],
            ["🛡️ Enable All 3", "🔓 Disable All 3"],
            ["⬅️ Back to Admin", "← Menu"],
        ]
    )
    return text, markup


async def handle_verify_settings(ctx: BotContext, *, edit: bool = True) -> None:
    """Display interactive verification & profile check toggles to admins."""
    if not await require_admin(ctx):
        return
    config = ctx.db.get_bot_config()
    text, markup = _render_verify_settings_payload(config)
    await ctx.tg.send_message(
        ctx.chat_id, text, parse_mode="HTML", reply_markup=markup
    )


async def handle_toggle_verify(ctx: BotContext) -> None:
    """Toggle single or all verification/profile methods from Telegram admin inline menu."""
    if not await require_admin(ctx):
        return
    target = ctx.args.strip().lower()
    config = ctx.db.get_bot_config()

    single_keys = {
        "avatar": "verify_avatar_enabled",
        "username": "verify_username_enabled",
        "nickname": "verify_nickname_enabled",
        "captcha": "verify_captcha_enabled",
        "phone": "verify_phone_enabled",
        "ip": "verify_ip_enabled",
    }
    if target in single_keys:
        key = single_keys[target]
        config = ctx.db.update_bot_config({key: not bool(config.get(key))})
    elif target == "all_on":
        config = ctx.db.update_bot_config(
            {
                "verify_captcha_enabled": True,
                "verify_phone_enabled": True,
                "verify_ip_enabled": True,
            }
        )
    elif target == "all_off":
        config = ctx.db.update_bot_config(
            {
                "verify_captcha_enabled": False,
                "verify_phone_enabled": False,
                "verify_ip_enabled": False,
            }
        )

    await handle_verify_settings(ctx, edit=True)


def _channels_reply_keyboard() -> dict:
    return reply_keyboard(
        [
            ["➕ Bulk Add Channels / Groups", "🔍 Check All Channels"],
            ["📋 List Channels", "🗑 Clear Channels"],
            ["⬅️ Back to Admin", "← Menu"],
        ]
    )


async def handle_channels_menu(ctx: BotContext) -> None:
    """Combined Telegram command (/channels) to bulk-add, check, list, or clear channels & groups."""
    if not await require_admin(ctx):
        return

    arg = ctx.args.strip()
    lower = arg.lower()

    if lower == "bulk":
        ctx.db.set_user_state(ctx.user_id, {"command": "/channelsBulkAdd"})
        await ctx.tg.send_message(
            ctx.chat_id,
            (
                "📢 <b>Bulk Add Channels &amp; Groups</b>\n\n"
                "Send one or more Telegram channel/group links or IDs (one per line):\n\n"
                "<code>https://t.me/channel1\n"
                "https://t.me/channel2\n"
                "-1001234567890 https://t.me/+invite</code>"
            ),
            parse_mode="HTML",
            reply_markup=reply_keyboard([["⛔ Cancel"]]),
        )
        return

    if lower == "check":
        await handle_check_all_channels(ctx)
        return

    if lower == "list":
        config = ctx.db.get_bot_config()
        entries = normalize_membership_channels(config.get("membership_channels") or [])
        if not entries:
            await ctx.tg.send_message(
                ctx.chat_id,
                "📭 No Force-Sub channels or groups are registered yet.",
                reply_markup=_channels_reply_keyboard(),
            )
            return
        lines = [
            f"<b>📢 Registered Channels &amp; Groups ({len(entries)}):</b>\n"
        ]
        for idx, e in enumerate(entries, start=1):
            lines.append(
                f"{idx}. <b>{escape_html(e['title'])}</b> — <code>{escape_html(e['chat_id'])}</code> ({escape_html(e['kind'])})"
            )
        await ctx.tg.send_message(
            ctx.chat_id,
            "\n".join(lines),
            parse_mode="HTML",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    if lower == "clear":
        ctx.db.update_bot_config({"membership_channels": [], "required_channel": ""})
        await ctx.tg.send_message(
            ctx.chat_id,
            "🗑 Cleared all registered channels and groups.",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    # If links were passed directly after `/channels ...`, process them immediately
    if arg:
        await _process_bulk_channels_text(ctx, arg)
        return

    config = ctx.db.get_bot_config()
    entries = normalize_membership_channels(config.get("membership_channels") or [])
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "📢 <b>Channel &amp; Group Management</b>\n\n"
            f"Registered chats: <b>{len(entries)}</b>\n"
            "Choose an action below or run <code>/channels</code> followed by links (one per line)."
        ),
        parse_mode="HTML",
        reply_markup=_channels_reply_keyboard(),
    )


async def handle_channels_bulk_add_reply(ctx: BotContext) -> None:
    """Process multi-line channel/group links sent by an admin."""
    if not await require_admin(ctx):
        return
    await _process_bulk_channels_text(ctx, ctx.text)


async def _process_bulk_channels_text(ctx: BotContext, raw_text: str) -> None:
    res = await bulk_add_channels_and_groups(ctx.db, ctx.tg, raw_text)
    if not res.get("ok"):
        await ctx.tg.send_message(
            ctx.chat_id,
            f"❌ {escape_html(res.get('error', 'Failed to process channels.'))}",
            parse_mode="HTML",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    results = res.get("results") or []
    if not results:
        await ctx.tg.send_message(
            ctx.chat_id,
            "⚠️ No links or chat IDs were found in your message.",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    lines = [
        f"📢 <b>Bulk Channel/Group Results</b> (Added: <b>{res.get('added_count', 0)}</b>):\n"
    ]
    for item in results:
        icon = "✅" if item.get("ok") else ("⚠️" if item.get("status") == "duplicate" else "❌")
        label = escape_html(item.get("title") or item.get("chat_id") or item.get("input"))
        reason = escape_html(item.get("reason", ""))
        lines.append(f"{icon} <b>{label}</b> — {reason}")

    await ctx.tg.send_message(
        ctx.chat_id,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=_channels_reply_keyboard(),
    )


async def handle_check_all_channels(ctx: BotContext) -> None:
    """Quickly verify bot membership and admin permissions across all registered chats."""
    if not await require_admin(ctx):
        return
    res = await check_all_registered_channels(ctx.db, ctx.tg)
    if not res.get("ok"):
        await ctx.tg.send_message(
            ctx.chat_id,
            f"❌ {escape_html(res.get('error', 'Permission check failed.'))}",
            parse_mode="HTML",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    total = int(res.get("total", 0))
    if total == 0:
        await ctx.tg.send_message(
            ctx.chat_id,
            "📭 No channels or groups registered to check.",
            reply_markup=_channels_reply_keyboard(),
        )
        return

    valid = res.get("valid") or []
    invalid = res.get("invalid") or []
    lines = [
        f"🔍 <b>Channel/Group Permission Check</b>\n"
        f"Total: <b>{total}</b> | Valid: <b>{len(valid)}</b> | Issues: <b>{len(invalid)}</b>\n"
    ]
    for item in res.get("results") or []:
        icon = "✅" if item.get("ok") else "❌"
        lines.append(
            f"{icon} <b>{escape_html(item.get('title'))}</b> (<code>{escape_html(item.get('chat_id'))}</code>) — {escape_html(item.get('reason'))}"
        )

    await ctx.tg.send_message(
        ctx.chat_id,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup=_channels_reply_keyboard(),
    )


async def handle_web_panel_link(ctx: BotContext) -> None:
    """Generate a 15-minute signed one-click login link to the Web Admin Panel."""
    if not await require_admin(ctx):
        return

    config = ctx.db.get_bot_config()
    base_url = ctx.public_base_url or str(config.get("public_base_url") or "").rstrip("/")
    token = create_magic_login_token(ctx.db, ctx.settings, ctx.user_id)

    if base_url:
        login_url = f"{base_url}/admin?token={token}"
        await ctx.tg.send_message(
            ctx.chat_id,
            (
                "🌐 <b>Web Admin Panel</b>\n\n"
                "Click below to sign in (link valid for 15 minutes):"
            ),
            parse_mode="HTML",
            reply_markup={
                "inline_keyboard": [[{"text": "🚀 Launch Admin Dashboard", "url": login_url}]]
            },
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            (
                "🌐 <b>Web Admin Panel Token</b>\n\n"
                "Open <code>https://&lt;your-vercel-domain&gt;/admin?token="
                f"{token}</code>\n\n<i>(Valid for 15 minutes.)</i>"
            ),
            parse_mode="HTML",
        )


async def handle_iamadmin(ctx: BotContext) -> None:
    """Allow the configured OWNER_ID to register themselves as an admin in DB."""
    if not await require_owner(ctx):
        return
    ctx.db.set_user_admin(ctx.user_id, True)
    await ctx.tg.send_message(ctx.chat_id, "✅ You are now set as admin!")


async def handle_add_admin_prompt(ctx: BotContext) -> None:
    """Prompt owner for a user ID to promote to admin."""
    if not await require_owner(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/AddAdmin"})
    await ctx.tg.send_message(ctx.chat_id, "Send user Telegram ID to promote")


async def handle_add_admin_reply(ctx: BotContext) -> None:
    """Promote the target user ID to admin."""
    if not await require_owner(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    ctx.db.set_user_admin(target_id, True)
    await ctx.tg.send_message(target_id, "🎉 You’ve been promoted to Admin!")
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ <code>{target_id}</code> is now an admin.",
        parse_mode="HTML",
    )


async def handle_remove_admin_prompt(ctx: BotContext) -> None:
    """Prompt owner for a user ID to demote from admin."""
    if not await require_owner(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/RemoveAdmin"})
    await ctx.tg.send_message(ctx.chat_id, "Send the Telegram ID to remove admin")


async def handle_remove_admin_reply(ctx: BotContext) -> None:
    """Remove admin privileges from the target user ID."""
    if not await require_owner(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    ctx.db.set_user_admin(target_id, False)
    await ctx.tg.send_message(target_id, "🔻 You’ve been removed from Admin.")
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ <code>{target_id}</code> has been demoted.",
        parse_mode="HTML",
    )


async def handle_ban_prompt(ctx: BotContext) -> None:
    """Prompt admin for a user ID to ban."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/ban"})
    await ctx.tg.send_message(ctx.chat_id, "Enter the user's Telegram ID to ban")


async def handle_ban_reply(ctx: BotContext) -> None:
    """Ban the target user ID."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return
    if ctx.settings.owner_id and target_id == ctx.settings.owner_id:
        await ctx.tg.send_message(ctx.chat_id, "⛔ Cannot ban the bot owner.")
        return

    ctx.db.set_user_ban(target_id, True)
    await ctx.tg.send_message(target_id, "🚫 You have been banned by the admin.")
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ User <code>{target_id}</code> has been banned.",
        parse_mode="HTML",
    )


async def handle_unban_prompt(ctx: BotContext) -> None:
    """Prompt admin for a user ID to unban."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/unban"})
    await ctx.tg.send_message(ctx.chat_id, "Enter Telegram ID to unban")


async def handle_unban_reply(ctx: BotContext) -> None:
    """Unban the target user ID."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    ctx.db.set_user_ban(target_id, False)
    await ctx.tg.send_message(target_id, "✅ You have been unbanned by the admin.")
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ User <code>{target_id}</code> has been unbanned.",
        parse_mode="HTML",
    )


async def handle_change_bal_prompt(ctx: BotContext) -> None:
    """Step 1 of /ChangeBal: ask admin for target Telegram ID."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/ChangeBal"})
    await ctx.tg.send_message(ctx.chat_id, "Send the user's Telegram ID")


async def handle_change_bal_target_reply(ctx: BotContext) -> None:
    """Step 2 of /ChangeBal: store target ID and ask for point amount."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "PTS")
    ctx.db.set_user_state(
        ctx.user_id, {"command": "Change2", "target_id": target_id}
    )
    await ctx.tg.send_message(ctx.chat_id, f"Enter the amount of {coin_name} to add")


async def handle_change2_reply(ctx: BotContext, state: dict) -> None:
    """Step 3 of /ChangeBal: add the point amount to target user's balance."""
    if not await require_admin(ctx):
        return
    target_id = state.get("target_id")
    amount = parse_float_arg(ctx.text)
    if not target_id or amount is None:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a valid numeric amount.")
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    new_bal = ctx.db.add_balance(int(target_id), amount)
    amt_str = format_num(amount)
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    sign = "➕" if amount >= 0 else "➖"
    ctx.db.add_user_history(
        int(target_id), f"{sign} Admin: <u>{amt_str} {coin_name}</u> {ts}"
    )

    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ Added {amt_str} {coin_name} to <code>{target_id}</code> (New balance: {format_num(new_bal)} {coin_name}).",
        parse_mode="HTML",
    )
    await ctx.tg.send_message(
        int(target_id),
        f"💸 Admin has updated your balance by {amt_str} {coin_name} (Balance: {format_num(new_bal)} {coin_name}).",
    )


async def handle_contact_user_prompt(ctx: BotContext) -> None:
    """Step 1 of /contactuser: ask admin for target Telegram ID."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/contactuser"})
    await ctx.tg.send_message(ctx.chat_id, "✅ Send User Telegram Id To Send Message:")


async def handle_contact_user_target_reply(ctx: BotContext) -> None:
    """Step 2 of /contactuser: store target ID and prompt for message content."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    ctx.db.set_user_state(
        ctx.user_id, {"command": "/dmuser", "target_id": target_id}
    )
    await ctx.tg.send_message(ctx.chat_id, "What to say")


async def handle_dmuser_reply(ctx: BotContext, state: dict) -> None:
    """Step 3 of /contactuser: deliver admin's direct message to the user."""
    if not await require_admin(ctx):
        return
    target_id = state.get("target_id")
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❌ Target user ID missing.")
        return

    await ctx.tg.send_message(
        int(target_id),
        (
            "<b>💬 Message From Admin</b>\n"
            "➖➖➖➖➖➖➖➖➖➖➖➖\n"
            f"<b>➡️ Admin Message = {escape_html(ctx.text)}</b>"
        ),
        parse_mode="HTML",
    )
    await ctx.tg.send_message(
        ctx.chat_id,
        f"<b>📞 Message Sent To User =</b> <code>{target_id}</code>",
        parse_mode="HTML",
    )


async def handle_find_user_bal_prompt(ctx: BotContext) -> None:
    """Prompt admin for a user ID to inspect points, referrals, and wallet."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/FindUserBal"})
    await ctx.tg.send_message(ctx.chat_id, "Enter the user's Telegram ID")


async def handle_find_user_bal_reply(ctx: BotContext) -> None:
    """Return the requested user's points, locked points, referrals, and wallet."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    target = ctx.db.get_user(target_id)
    bal = format_num(float(target.get("balance", 0.0))) if target else "0"
    locked = format_num(float(target.get("locked_balance", 0.0))) if target else "0"
    refs = int(target.get("referral_count", 0)) if target else 0
    wallet = target.get("wallet") if target and target.get("wallet") else "not set"
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            f"🔎 <b>User</b> <code>{target_id}</code>\n"
            f"🪙 {coin_name} Points: <b>{bal}</b> (Locked: {locked})\n"
            f"👥 Referrals: <b>{refs}</b>\n"
            f"💳 Wallet: <code>{escape_html(wallet)}</code>"
        ),
        parse_mode="HTML",
    )


async def handle_change_bonus_prompt(ctx: BotContext) -> None:
    """Prompt admin for new bonus amount."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/ChangeBonus"})
    await ctx.tg.send_message(ctx.chat_id, "📥 Enter the Bonus Value")


async def handle_change_bonus_reply(ctx: BotContext) -> None:
    """Update bonus setting in MongoDB."""
    if not await require_admin(ctx):
        return
    val = parse_float_arg(ctx.text)
    if val is None or val <= 0:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a positive numeric value.")
        return

    ctx.db.update_bot_config({"bonus": val})
    await ctx.tg.send_message(ctx.chat_id, f"🎁 Bonus amount set to: {format_num(val)}")


async def handle_refer_bonus_prompt(ctx: BotContext) -> None:
    """Prompt admin for new referral reward amount."""
    if not await require_admin(ctx):
        return
    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "PTS")
    ctx.db.set_user_state(ctx.user_id, {"command": "/ReferBonus"})
    await ctx.tg.send_message(ctx.chat_id, f"Input referral reward in {coin_name}")


async def handle_refer_bonus_reply(ctx: BotContext) -> None:
    """Update referral reward setting in MongoDB."""
    if not await require_admin(ctx):
        return
    val = parse_float_arg(ctx.text)
    if val is None or val < 0:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a valid non-negative number.")
        return

    updated = ctx.db.update_bot_config({"ref_bonus": val})
    coin_name = str(updated.get("coin_name") or "PTS")
    await ctx.tg.send_message(
        ctx.chat_id, f"✅ Referral bonus set to: {format_num(val)} {coin_name}"
    )


async def handle_min_with_prompt(ctx: BotContext) -> None:
    """Prompt admin for new minimum withdrawal amount."""
    if not await require_admin(ctx):
        return
    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "PTS")
    ctx.db.set_user_state(ctx.user_id, {"command": "/MinWith"})
    await ctx.tg.send_message(ctx.chat_id, f"✏️ Input Minimum {coin_name} to Withdraw")


async def handle_min_with_reply(ctx: BotContext) -> None:
    """Update minimum withdrawal setting in MongoDB."""
    if not await require_admin(ctx):
        return
    val = parse_float_arg(ctx.text)
    if val is None or val <= 0:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a positive numeric value.")
        return

    updated = ctx.db.update_bot_config({"min_withdraw": val})
    coin_name = str(updated.get("coin_name") or "PTS")
    await ctx.tg.send_message(
        ctx.chat_id, f"✅ Minimum withdrawal amount set to: {format_num(val)} {coin_name}"
    )


async def handle_pending(ctx: BotContext) -> None:
    """List all pending withdrawal requests for admin review."""
    if not await require_admin(ctx):
        return

    pending = ctx.db.list_pending_withdrawals()
    if not pending:
        await ctx.tg.send_message(ctx.chat_id, "📭 No pending withdrawals.")
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 1.0))

    lines = ["<b>🕒 Pending Withdrawal Requests:</b>\n"]
    buttons: list[list[dict[str, str]]] = []
    for idx, req in enumerate(pending, start=1):
        amt = float(req.get("amount", 0.0))
        amt_str = format_num(amt)
        inr_str = format_inr(amt, rate)
        wid = req["wid"]
        uid = req["user_id"]
        created_at = req.get("created_at")
        time_str = (
            created_at.strftime("%Y-%m-%d %H:%M UTC")
            if hasattr(created_at, "strftime")
            else str(created_at)
        )
        lines.append(
            f"🔢 <b>#{idx}</b> (<code>{wid}</code>)\n"
            f"👤 <b>Name:</b> {escape_html(req.get('name'))} (@{escape_html(req.get('username'))})\n"
            f"🆔 <b>ID:</b> <code>{uid}</code>\n"
            f"💳 <b>Wallet:</b> <code>{escape_html(req.get('wallet'))}</code>\n"
            f"💰 <b>Amount:</b> {amt_str} {coin_name} ({currency}{inr_str})\n"
            f"📅 <b>Time:</b> {time_str}\n"
        )
        buttons.append(
            [
                {"text": f"✅ Approve #{idx}", "callback_data": f"/approve {wid}"},
                {"text": f"❌ Reject #{idx}", "callback_data": f"/decline {wid}"},
            ]
        )

    await ctx.tg.send_message(
        ctx.chat_id,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup={"inline_keyboard": buttons},
    )


async def handle_approve(ctx: BotContext) -> None:
    """Approve a pending withdrawal, release locked balance, log history, and notify public log."""
    if not await require_admin(ctx):
        return

    identifier = ctx.args.strip()
    if not identifier:
        await ctx.tg.send_message(ctx.chat_id, "❗ Usage: /approve <user_id_or_wid>")
        return

    req = ctx.db.resolve_withdrawal(identifier, "approved", ctx.user_id)
    if req is None:
        await ctx.tg.send_message(
            ctx.chat_id, f"❌ No pending request found for: {identifier}"
        )
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 1.0))

    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])

    clawback_line = ""
    if config.get("referral_clawback_enabled", False):
        cb_cnt, cb_amt = await run_referral_clawback_for_user(
            ctx.db, ctx.tg, config, user_id
        )
        if cb_cnt > 0:
            clawback_line = f"\n⚠️ <b>Clawback Applied:</b> {cb_cnt} ref(s), -{format_num(cb_amt)} {coin_name}"

    ctx.db.release_locked_balance(user_id, amt, refund_to_balance=False)

    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        user_id, f"➖ Withdraw: <u>{format_num(amt)} {coin_name}</u> {ts}"
    )

    user_msg = render_dynamic_text(
        config,
        "txt_withdraw_approved_user",
        amount=format_num(amt),
        fiat_value=inr_str,
        wallet=escape_html(req.get("wallet")),
    )
    await ctx.tg.send_message(user_id, user_msg, parse_mode="HTML")

    target_user = ctx.db.get_user(user_id)
    user_link = format_user_link(
        user_id,
        str(req.get("name") or "User"),
        target_user.get("last_name") if target_user else None,
        None if req.get("username") == "N/A" else req.get("username"),
    )
    admin_text = (
        "☑️ <b>User's Withdrawal Request Confirmed!</b> #withdraw\n\n"
        f"👤 <b>User:</b> {user_link}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
        f"💰 <b>Amount:</b> {format_num(amt)} {coin_name} ({currency}{inr_str})\n"
        f"💳 <b>Wallet:</b> <code>{escape_html(req.get('wallet'))}</code>\n"
        f"🔖 <b>Request ID:</b> <code>{req['wid']}</code>"
        f"{clawback_line}"
    )
    if ctx.is_callback and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id,
            ctx.message_id,
            admin_text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            admin_text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )

    public_log = str(config.get("public_log_channel") or "").strip()
    if public_log:
        pub_chat, pub_thread = resolve_log_target(public_log)
        if pub_chat:
            bot_username = await get_bot_username(ctx, config)
            await ctx.tg.send_message(
                pub_chat,
                (
                    "📤 <b>New Withdrawal Sent</b>\n\n"
                    f"👤 <b>User:</b> {escape_html(req.get('name'))}\n"
                    f"💰 <b>Amount:</b> {format_num(amt)} {coin_name} ({currency}{inr_str})\n\n"
                    "💳 <b>Wallet Address:</b> <u>Hidden</u>"
                ),
                parse_mode="HTML",
                reply_markup={
                    "inline_keyboard": [[{"text": "🤖 Bot", "url": f"https://t.me/{bot_username}"}]]
                },
                message_thread_id=pub_thread,
            )

    if str(config.get("log_chat_id") or "").strip():
        log_chat, log_thread = get_admin_log_target(config)
        if log_chat and str(log_chat) != str(ctx.chat_id):
            await ctx.tg.send_message(
                log_chat,
                admin_text,
                parse_mode="HTML",
                disable_web_page_preview=True,
                message_thread_id=log_thread,
            )


async def handle_decline(ctx: BotContext) -> None:
    """Reject a pending withdrawal request and refund locked points back to balance."""
    if not await require_admin(ctx):
        return

    identifier = ctx.args.strip()
    if not identifier:
        await ctx.tg.send_message(ctx.chat_id, "❗ Usage: /decline <user_id_or_wid>")
        return

    req = ctx.db.resolve_withdrawal(identifier, "declined", ctx.user_id)
    if req is None:
        await ctx.tg.send_message(
            ctx.chat_id, f"❌ No pending request found for: {identifier}"
        )
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 1.0))

    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])
    ctx.db.release_locked_balance(user_id, amt, refund_to_balance=True)

    user_msg = render_dynamic_text(
        config,
        "txt_withdraw_rejected_user",
        amount=format_num(amt),
        fiat_value=inr_str,
        wallet=escape_html(req.get("wallet")),
    )
    await ctx.tg.send_message(user_id, user_msg, parse_mode="HTML")

    admin_text = (
        "❌ <b>User's Withdrawal Request Rejected!</b> #withdraw\n\n"
        f"👤 <b>Name:</b> {escape_html(req.get('name'))}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
        f"💰 <b>Amount:</b> {format_num(amt)} {coin_name} ({currency}{inr_str})\n"
        f"💳 <b>Wallet:</b> <code>{escape_html(req.get('wallet'))}</code>\n"
        f"🔖 <b>Request ID:</b> <code>{req['wid']}</code>"
    )
    if ctx.is_callback and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id,
            ctx.message_id,
            admin_text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            admin_text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )


async def handle_broadcast(ctx: BotContext) -> None:
    """Broadcast a replied-to message (text or media) to all registered users."""
    if not await require_owner(ctx):
        return

    if not ctx.reply_to_message:
        await ctx.tg.send_message(
            ctx.chat_id,
            "Please reply to a message, media, or text with /broadcast to broadcast.",
        )
        return

    reply_msg_id = ctx.reply_to_message.get("message_id")
    user_ids = ctx.db.list_all_user_ids()
    sent_count = 0
    failed_count = 0

    for uid in user_ids:
        if reply_msg_id:
            res = await ctx.tg.copy_message(
                chat_id=uid,
                from_chat_id=ctx.chat_id,
                message_id=int(reply_msg_id),
            )
        else:
            body = (
                ctx.reply_to_message.get("text")
                or ctx.reply_to_message.get("caption")
                or "Announcement"
            )
            res = await ctx.tg.send_message(uid, body)

        if res.get("ok"):
            sent_count += 1
        else:
            failed_count += 1

    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ Broadcast complete: {sent_count} sent, {failed_count} failed (total {len(user_ids)}).",
    )


async def handle_clone(ctx: BotContext) -> None:
    """Explain self-hosting / cloning for Vercel + MongoDB Atlas."""
    if not await require_admin(ctx):
        return
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "🧬 <b>Deploy / Clone This Bot</b>\n\n"
            "This Python version runs on <b>Vercel + MongoDB Atlas</b>.\n"
            "To clone it for another client, deploy a new Vercel project with only "
            "<code>BOT_TOKEN</code>, <code>MONGODB_URI</code>, and <code>OWNER_ID</code>, "
            "then configure everything else from the Web Admin Panel."
        ),
        parse_mode="HTML",
    )
