"""Admin panel, Web Panel magic-link login, moderation, and payout commands."""

from __future__ import annotations

from app.auth import create_magic_login_token
from app.handlers.common import (
    BotContext,
    escape_html,
    format_inr,
    format_num,
    parse_float_arg,
    parse_int_arg,
    require_admin,
    require_owner,
)


async def handle_admin_panel(ctx: BotContext) -> None:
    """Display the inline admin control panel."""
    if not ctx.db.is_user_admin(ctx.user_id):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ You are not authorized to access the Admin Panel."
        )
        return

    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "YEY")

    buttons = [
        [{"text": "🌐 Open Web Admin Panel", "callback_data": "/panel"}],
        [{"text": "🎙️ Broadcast", "callback_data": "/broadcast"}],
        [
            {"text": "⚠️ Ban", "callback_data": "/ban"},
            {"text": "🔓 Unban", "callback_data": "/unban"},
        ],
        [{"text": f"🕹️ Change {coin_name} Balance", "callback_data": "/ChangeBal"}],
        [{"text": "📤 Message User", "callback_data": "/contactuser"}],
        [
            {"text": "🎁 Update Daily Bonus", "callback_data": "/ChangeBonus"},
            {"text": "📢 Update Refer Bonus", "callback_data": "/ReferBonus"},
        ],
        [
            {"text": "💰 Set Min Withdraw", "callback_data": "/MinWith"},
            {"text": "🕒 Pending Withdrawals", "callback_data": "/pending"},
        ],
        [{"text": "💼 Check User Wallet", "callback_data": "/FindUserBal"}],
        [
            {"text": "➕ Add Admin", "callback_data": "/AddAdmin"},
            {"text": "➖ Remove Admin", "callback_data": "/RemoveAdmin"},
        ],
    ]
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            f'👋 Welcome <a href="tg://user?id={ctx.user_id}">{escape_html(ctx.first_name)}</a>\n\n'
            "🔒 You are in Admin Panel\n"
            "💡 Use <b>Open Web Admin Panel</b> to configure all bot texts, video tiers, "
            "currencies, maintenance mode, and payouts in one place."
        ),
        parse_mode="HTML",
        reply_markup={"inline_keyboard": buttons},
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
    """Step 2 of /ChangeBal: store target ID and ask for coin amount."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "YEY")
    ctx.db.set_user_state(
        ctx.user_id, {"command": "Change2", "target_id": target_id}
    )
    await ctx.tg.send_message(ctx.chat_id, f"Enter the amount of {coin_name} to add")


async def handle_change2_reply(ctx: BotContext, state: dict) -> None:
    """Step 3 of /ChangeBal: add the coin amount to target user's balance."""
    if not await require_admin(ctx):
        return
    target_id = state.get("target_id")
    amount = parse_float_arg(ctx.text)
    if not target_id or amount is None:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a valid numeric amount.")
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "YEY")
    new_bal = ctx.db.add_balance(int(target_id), amount)
    amt_str = format_num(amount)
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ Added {amt_str} {coin_name} to <code>{target_id}</code> (New balance: {format_num(new_bal)} {coin_name}).",
        parse_mode="HTML",
    )
    await ctx.tg.send_message(
        int(target_id),
        f"💸 Admin has added {amt_str} {coin_name} Coins to your account.",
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
    """Prompt admin for a user ID to inspect coin balance and wallet."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/FindUserBal"})
    await ctx.tg.send_message(ctx.chat_id, "Enter the user's Telegram ID")


async def handle_find_user_bal_reply(ctx: BotContext) -> None:
    """Return the requested user's coin balance and UPI wallet."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.text)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please send a valid numeric Telegram ID.")
        return

    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "YEY")
    target = ctx.db.get_user(target_id)
    bal = format_num(float(target.get("balance", 0.0))) if target else "0"
    wallet = target.get("wallet") if target and target.get("wallet") else "not set"
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            f"🔎 {coin_name} Balance of User <code>{target_id}</code>: <b>{bal}</b>\n"
            f"💳 UPI Wallet: <code>{escape_html(wallet)}</code>"
        ),
        parse_mode="HTML",
    )


async def handle_change_bonus_prompt(ctx: BotContext) -> None:
    """Prompt admin for new daily bonus amount."""
    if not await require_admin(ctx):
        return
    ctx.db.set_user_state(ctx.user_id, {"command": "/ChangeBonus"})
    await ctx.tg.send_message(ctx.chat_id, "📥 Enter the Bonus Value")


async def handle_change_bonus_reply(ctx: BotContext) -> None:
    """Update daily bonus setting in MongoDB."""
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
    coin_name = str(config.get("coin_name") or "YEY")
    ctx.db.set_user_state(ctx.user_id, {"command": "/ReferBonus"})
    await ctx.tg.send_message(ctx.chat_id, f"Input referral reward in {coin_name} coins")


async def handle_refer_bonus_reply(ctx: BotContext) -> None:
    """Update referral reward setting in MongoDB."""
    if not await require_admin(ctx):
        return
    val = parse_float_arg(ctx.text)
    if val is None or val < 0:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a valid non-negative number.")
        return

    updated = ctx.db.update_bot_config({"ref_bonus": val})
    coin_name = str(updated.get("coin_name") or "YEY")
    await ctx.tg.send_message(
        ctx.chat_id, f"✅ Referral bonus set to: {format_num(val)} {coin_name} Coin(s)"
    )


async def handle_min_with_prompt(ctx: BotContext) -> None:
    """Prompt admin for new minimum withdrawal amount."""
    if not await require_admin(ctx):
        return
    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "YEY")
    ctx.db.set_user_state(ctx.user_id, {"command": "/MinWith"})
    await ctx.tg.send_message(ctx.chat_id, f"✏️ Input Minimum {coin_name} Coin to Withdraw")


async def handle_min_with_reply(ctx: BotContext) -> None:
    """Update minimum withdrawal setting in MongoDB."""
    if not await require_admin(ctx):
        return
    val = parse_float_arg(ctx.text)
    if val is None or val <= 0:
        await ctx.tg.send_message(ctx.chat_id, "❗ Please enter a positive numeric value.")
        return

    updated = ctx.db.update_bot_config({"min_withdraw": val})
    coin_name = str(updated.get("coin_name") or "YEY")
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
    coin_name = escape_html(config.get("coin_name") or "YEY")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 0.1))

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
            f"💳 <b>UPI:</b> <code>{escape_html(req.get('wallet'))}</code>\n"
            f"💰 <b>Amount:</b> {amt_str} {coin_name} ({currency}{inr_str})\n"
            f"📅 <b>Time:</b> {time_str}\n"
        )
        buttons.append(
            [
                {"text": f"✅ Approve #{idx}", "callback_data": f"/approve {wid}"},
                {"text": f"❌ Decline #{idx}", "callback_data": f"/decline {wid}"},
            ]
        )

    await ctx.tg.send_message(
        ctx.chat_id,
        "\n".join(lines),
        parse_mode="HTML",
        reply_markup={"inline_keyboard": buttons},
    )


async def handle_approve(ctx: BotContext) -> None:
    """Approve a pending withdrawal request by user ID or withdrawal ID."""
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
    coin_name = escape_html(config.get("coin_name") or "YEY")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 0.1))

    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])

    await ctx.tg.send_message(
        user_id,
        (
            f"✅ Your withdrawal of {format_num(amt)} {coin_name} ({currency}{inr_str}) has been approved!\n\n"
            f"💳 Sent to UPI: <code>{escape_html(req.get('wallet'))}</code>"
        ),
        parse_mode="HTML",
    )
    await ctx.tg.send_message(
        ctx.chat_id,
        f"🎉 Approved withdrawal (<code>{req['wid']}</code>) for user ID: <code>{user_id}</code>",
        parse_mode="HTML",
    )


async def handle_decline(ctx: BotContext) -> None:
    """Decline a pending withdrawal request and refund the deducted coins."""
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
    coin_name = str(config.get("coin_name") or "YEY")
    currency = str(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 0.1))

    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])
    ctx.db.add_balance(user_id, amt)

    await ctx.tg.send_message(
        user_id,
        (
            f"❌ Your withdrawal of {format_num(amt)} {coin_name} ({currency}{inr_str}) was declined.\n\n"
            f"💸 {format_num(amt)} {coin_name} Coins have been refunded to your wallet.\n"
            "If you find any problem you can contact admin using /report."
        ),
    )
    await ctx.tg.send_message(
        ctx.chat_id,
        f"✅ Declined withdrawal (<code>{req['wid']}</code>) for user ID: <code>{user_id}</code>",
        parse_mode="HTML",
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
