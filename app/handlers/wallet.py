"""Profile, points/balance, transaction history, wallet, and withdrawal flows."""

from __future__ import annotations

from app.handlers.common import (
    BotContext,
    check_required_channel,
    escape_html,
    format_inr,
    format_num,
    format_user_link,
    get_admin_log_target,
    parse_float_arg,
    render_dynamic_text,
)


async def handle_profile(ctx: BotContext, edit: bool = False) -> None:
    """Display user's points/balance, locked balance, referrals, and wallet."""
    config = ctx.db.get_bot_config()
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    coin_name = escape_html(config.get("coin_name") or "PTS")
    locked = float(user.get("locked_balance", 0.0))
    locked_line = (
        f"🔐 <b>Locked Balance:</b> <code>{format_num(locked)} {coin_name}</code>\n"
        if locked > 0
        else ""
    )
    wallet = user.get("wallet")
    wallet_btn_txt = "Change" if wallet else "Set"

    ctx.user_doc = user
    txt = render_dynamic_text(
        config,
        "txt_profile",
        ctx=ctx,
        locked_balance_line=locked_line,
    )
    markup = {
        "inline_keyboard": [
            [
                {"text": f"💳 {wallet_btn_txt} Wallet", "callback_data": "/setwallet"},
                {"text": "🕒 Activity", "callback_data": "/checkHistory"},
            ],
            [{"text": "← Menu", "callback_data": "/homeMenu back"}],
        ]
    }

    if edit and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id,
            ctx.message_id,
            txt,
            parse_mode="HTML",
            reply_markup=markup,
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            txt,
            parse_mode="HTML",
            reply_markup=markup,
        )


async def handle_check_history(ctx: BotContext) -> None:
    """Display the user's recent 10 transaction history items."""
    config = ctx.db.get_bot_config()
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    items = list(user.get("history") or [])
    if not items:
        hist_txt = render_dynamic_text(config, "txt_history_empty", ctx=ctx)
    else:
        hist_txt = "\n\n".join(f"{i}. {item}" for i, item in enumerate(items, start=1))

    txt = render_dynamic_text(config, "txt_history", ctx=ctx, history=hist_txt)
    markup = {"inline_keyboard": [[{"text": "← Back", "callback_data": "/profile back"}]]}

    if ctx.is_callback and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id,
            ctx.message_id,
            txt,
            parse_mode="HTML",
            reply_markup=markup,
            disable_web_page_preview=True,
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            txt,
            parse_mode="HTML",
            reply_markup=markup,
            disable_web_page_preview=True,
        )


async def handle_setwallet(ctx: BotContext) -> None:
    """Prompt user to set or update their payout wallet."""
    await handle_wallet_prompt(ctx)


async def handle_wallet_prompt(ctx: BotContext) -> None:
    """Prompt the user to enter their payout wallet address and enter /wallet state."""
    config = ctx.db.get_bot_config()
    if config.get("wallet_lock_on_pending_withdraw", True) and ctx.db.has_pending_withdrawal(
        ctx.user_id
    ):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_wallet_locked", ctx=ctx),
            parse_mode="HTML",
        )
        return

    ctx.db.set_user_state(ctx.user_id, {"command": "/wallet"})
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_set_wallet_prompt", ctx=ctx),
        parse_mode="HTML",
    )


async def handle_wallet_reply(ctx: BotContext) -> None:
    """Persist the user's wallet address and display confirmation + profile."""
    config = ctx.db.get_bot_config()
    if config.get("wallet_lock_on_pending_withdraw", True) and ctx.db.has_pending_withdrawal(
        ctx.user_id
    ):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_wallet_locked", ctx=ctx),
            parse_mode="HTML",
        )
        return

    wallet_addr = ctx.text.strip()
    if not wallet_addr:
        await ctx.tg.send_message(ctx.chat_id, "⚠️ Please send a valid wallet address.")
        return

    if config.get("wallet_block_duplicates", True):
        other = ctx.db.find_other_user_by_wallet(wallet_addr, ctx.user_id)
        if other:
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_wallet_duplicate", ctx=ctx),
                parse_mode="HTML",
            )
            return

    ctx.db.set_user_wallet(ctx.user_id, wallet_addr)
    ctx.user_doc = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(
            config,
            "txt_set_wallet_saved",
            ctx=ctx,
            wallet=escape_html(wallet_addr),
        ),
        parse_mode="HTML",
    )
    await handle_profile(ctx)


async def handle_withdraw(ctx: BotContext) -> None:
    """Start monetary withdrawal flow: validate membership, balance, wallet, then ask amount."""
    config = ctx.db.get_bot_config()
    if not config.get("withdrawals_enabled", True):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_disabled", ctx=ctx),
            parse_mode="HTML",
        )
        return

    if not await check_required_channel(ctx, config):
        return

    if not config.get("allow_multiple_pending_withdrawals", False) and ctx.db.has_pending_withdrawal(
        ctx.user_id
    ):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_pending_exists", ctx=ctx),
            parse_mode="HTML",
        )
        return

    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    ctx.user_doc = user
    balance = float(user.get("balance", 0.0))
    if balance <= 0:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_no_balance", ctx=ctx),
            parse_mode="HTML",
        )
        return

    if not user.get("wallet"):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_no_wallet", ctx=ctx),
            parse_mode="HTML",
            reply_markup={
                "inline_keyboard": [
                    [{"text": "🏦 Set Wallet Address", "callback_data": "/setwallet"}]
                ]
            },
        )
        return

    ctx.db.set_user_state(ctx.user_id, {"command": "/onWithdraw"})
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_withdraw_amount_prompt", ctx=ctx),
        parse_mode="HTML",
    )


async def handle_withdraw_amount_reply(ctx: BotContext) -> None:
    """Validate entered withdrawal amount and present Confirm / Cancel buttons."""
    config = ctx.db.get_bot_config()
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    ctx.user_doc = user

    amount = parse_float_arg(ctx.text)
    if amount is None or amount <= 0:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_invalid_amount", ctx=ctx),
            parse_mode="HTML",
        )
        return

    balance = float(user.get("balance", 0.0))
    if amount > balance:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_insufficient", ctx=ctx),
            parse_mode="HTML",
        )
        return

    min_w = float(config.get("min_withdraw", 50.0))
    max_w = float(config.get("max_withdraw", 5000.0))
    if amount < min_w:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_below_min", ctx=ctx),
            parse_mode="HTML",
        )
        return
    if max_w > 0 and amount > max_w:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_above_max", ctx=ctx),
            parse_mode="HTML",
        )
        return

    wallet_addr = str(user.get("wallet") or "")
    if not wallet_addr:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_no_wallet", ctx=ctx),
            parse_mode="HTML",
        )
        return

    req = ctx.db.create_withdrawal(
        user_id=ctx.user_id,
        name=ctx.first_name,
        username=ctx.username,
        wallet=wallet_addr,
        amount=amount,
        status="confirming",
    )
    wid = req["wid"]
    rate = float(config.get("coin_to_inr_rate", 1.0))

    txt = render_dynamic_text(
        config,
        "txt_withdraw_confirm",
        ctx=ctx,
        amount=format_num(amount),
        fiat_value=format_inr(amount, rate),
        wallet=escape_html(wallet_addr),
    )
    await ctx.tg.send_message(
        ctx.chat_id,
        txt,
        parse_mode="HTML",
        reply_markup={
            "inline_keyboard": [
                [
                    {"text": "☑️ Confirm", "callback_data": f"/confirmWithdraw {wid}"},
                    {"text": "❌ Cancel", "callback_data": f"/cancelWithdraw {wid}"},
                ]
            ]
        },
    )


async def handle_confirm_withdraw(ctx: BotContext) -> None:
    """Lock balance, mark withdrawal pending, and notify private log / owner."""
    wid = ctx.args.strip()
    if not wid:
        return

    config = ctx.db.get_bot_config()
    req = ctx.db.transition_withdrawal_status(wid, "confirming", "pending")
    if not req or int(req["user_id"]) != ctx.user_id:
        return

    amount = float(req.get("amount", 0.0))
    locked_user = ctx.db.lock_balance_if_sufficient(ctx.user_id, amount)
    if locked_user is None:
        ctx.db.transition_withdrawal_status(wid, "pending", "cancelled")
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_withdraw_insufficient", ctx=ctx),
            parse_mode="HTML",
        )
        return

    submitted_txt = render_dynamic_text(
        config,
        "txt_withdraw_submitted",
        ctx=ctx,
        amount=format_num(amount),
        wid=wid,
    )
    if ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id, ctx.message_id, submitted_txt, parse_mode="HTML"
        )
    else:
        await ctx.tg.send_message(ctx.chat_id, submitted_txt, parse_mode="HTML")

    target_chat, target_thread = get_admin_log_target(
        config,
        fallback_chat_id=(
            ctx.settings.owner_id if config.get("notify_owner_withdrawal", True) else 0
        ),
        prefer_private_channel=True,
    )
    if target_chat:
        coin_name = escape_html(config.get("coin_name") or "PTS")
        currency = escape_html(config.get("currency_symbol") or "₹")
        rate = float(config.get("coin_to_inr_rate", 1.0))
        wallet_type = escape_html(config.get("wallet_type") or "UPI ID")
        user_link = format_user_link(
            ctx.user_id, ctx.first_name, ctx.last_name, ctx.username
        )
        uname_line = f"\n📛 <b>Username:</b> @{escape_html(ctx.username)}" if ctx.username else ""
        time_str = req["created_at"].strftime("%Y-%m-%d %H:%M:%S UTC")

        await ctx.tg.send_message(
            target_chat,
            (
                "📤 <b>New Withdrawal Request</b> #withdraw\n\n"
                f"👤 <b>User:</b> {user_link}{uname_line}"
                f"\n🆔 <b>ID:</b> <code>{ctx.user_id}</code>"
                f"\n💰 <b>Amount:</b> {format_num(amount)} {coin_name} ({currency}{format_inr(amount, rate)})"
                f"\n💳 <b>{wallet_type}:</b> <code>{escape_html(req.get('wallet'))}</code>"
                f"\n🔖 <b>Request ID:</b> <code>{wid}</code>"
                f"\n⏱ <b>Time:</b> {time_str}"
            ),
            parse_mode="HTML",
            disable_web_page_preview=True,
            message_thread_id=target_thread,
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "✅ Approve", "callback_data": f"/approve {wid}"},
                        {"text": "❌ Reject", "callback_data": f"/decline {wid}"},
                    ]
                ]
            },
        )


async def handle_cancel_withdraw(ctx: BotContext) -> None:
    """Cancel an unconfirmed withdrawal request."""
    wid = ctx.args.strip()
    if not wid:
        return

    config = ctx.db.get_bot_config()
    req = ctx.db.transition_withdrawal_status(wid, "confirming", "cancelled")
    if not req or int(req["user_id"]) != ctx.user_id:
        return

    txt = render_dynamic_text(config, "txt_withdraw_cancelled", ctx=ctx)
    if ctx.message_id:
        await ctx.tg.edit_message_text(ctx.chat_id, ctx.message_id, txt, parse_mode="HTML")
    else:
        await ctx.tg.send_message(ctx.chat_id, txt, parse_mode="HTML")
