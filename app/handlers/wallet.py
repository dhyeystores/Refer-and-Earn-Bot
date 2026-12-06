"""Wallet, balance, and withdrawal commands driven by dynamic MongoDB settings."""

from __future__ import annotations

from app.db import utc_now
from app.handlers.common import BotContext, escape_html, format_inr, format_num


async def handle_balance(ctx: BotContext) -> None:
    """Show the user's current coin balance and a Withdraw button if enabled."""
    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "YEY")
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    balance = float(user.get("balance", 0.0))
    coins_str = format_num(balance)
    formatted_date = utc_now().strftime("%A %d %B %Y").replace(" 0", " ")

    reply_markup = None
    if config.get("withdrawals_enabled", True):
        reply_markup = {
            "inline_keyboard": [
                [
                    {
                        "text": f"💳 Withdraw {coins_str} {config.get('coin_name') or 'YEY'}",
                        "callback_data": "/withdraw",
                    }
                ]
            ]
        }

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            f"<b>👤 Name :</b> {escape_html(ctx.first_name)}"
            f"\n<b>🆔 User ID :</b> <code>{ctx.user_id}</code>"
            f"\n\n<b>🪙 {coin_name} Coin Balance :</b> <code>{coins_str} {coin_name}</code>"
            f"\n\n🗓️ Today is {formatted_date}"
        ),
        parse_mode="HTML",
        reply_markup=reply_markup,
    )


async def handle_setwallet(ctx: BotContext) -> None:
    """Display the currently configured UPI ID and a button to set/change it."""
    wallet = ctx.user_doc.get("wallet")
    if not wallet:
        text = (
            "<b>💡 Your current UPI ID is:</b> <code>not set</code>\n\n"
            "<i>It will be used for future withdrawals.</i>"
        )
        btn_text = "🚧 Set Wallet 🚧"
    else:
        text = (
            f"<b>💡 Your current UPI ID is:</b> <code>{escape_html(wallet)}</code>\n\n"
            "<i>This wallet will be used for all future withdrawals.</i>"
        )
        btn_text = "🚧 Change Wallet 🚧"

    await ctx.tg.send_message(
        ctx.chat_id,
        text,
        parse_mode="HTML",
        reply_markup={
            "inline_keyboard": [[{"text": btn_text, "callback_data": "/wallet"}]]
        },
    )


async def handle_wallet_prompt(ctx: BotContext) -> None:
    """Prompt the user to enter their UPI ID and enter /wallet reply state."""
    ctx.db.set_user_state(ctx.user_id, {"command": "/wallet"})
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "<b>✏️ Send your UPI ID (e.g., user@upi) to use for future withdrawals.</b>\n\n"
            "<i>⚠️ Make sure it's correct. This UPI will be used to send your money.</i>"
        ),
        parse_mode="HTML",
        reply_markup={
            "keyboard": [[{"text": "⛔ Cancel"}]],
            "resize_keyboard": True,
            "one_time_keyboard": True,
        },
    )


async def handle_wallet_reply(ctx: BotContext) -> None:
    """Persist the user's UPI ID reply and display their updated balance."""
    upi_id = ctx.text.strip()
    if not upi_id:
        await ctx.tg.send_message(ctx.chat_id, "⚠️ Please send a valid UPI ID.")
        return

    ctx.db.set_user_wallet(ctx.user_id, upi_id)
    await ctx.tg.send_message(
        ctx.chat_id,
        f"<b>✅ Wallet Set Successfully!</b>\n\n💡 UPI ID saved: <code>{escape_html(upi_id)}</code>",
        parse_mode="HTML",
        reply_markup={"remove_keyboard": True},
    )
    await handle_balance(ctx)


async def handle_withdraw(ctx: BotContext) -> None:
    """Validate balance & wallet, deduct MinW atomically, and notify admin."""
    config = ctx.db.get_bot_config()
    if not config.get("withdrawals_enabled", True):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ Withdrawals are currently disabled by admin."
        )
        return

    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    wallet = user.get("wallet")
    if not wallet:
        await ctx.tg.send_message(
            ctx.chat_id,
            "🚫 You haven't set your UPI ID yet.\nUse /setwallet to add your wallet.",
        )
        return

    min_w = float(config.get("min_withdraw", 100.0))
    if min_w <= 0:
        await ctx.tg.send_message(
            ctx.chat_id,
            "⚠️ Minimum withdrawal amount is not set properly by admin.",
        )
        return

    coin_name = escape_html(config.get("coin_name") or "YEY")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 0.1))
    balance = float(user.get("balance", 0.0))

    if balance < min_w:
        await ctx.tg.send_message(
            ctx.chat_id,
            (
                f"⛔ You need at least {format_num(min_w)} {coin_name} Coins to withdraw.\n\n"
                f"💰 Your Balance: <b>{format_num(balance)}</b> {coin_name}\n"
                f"🧾 Required: <b>{format_num(min_w)}</b> {coin_name} = {currency}{format_inr(min_w, rate)}"
            ),
            parse_mode="HTML",
        )
        return

    deducted = ctx.db.deduct_balance_if_sufficient(ctx.user_id, min_w)
    if deducted is None:
        await ctx.tg.send_message(
            ctx.chat_id,
            "⛔ Insufficient balance for withdrawal.",
        )
        return

    req = ctx.db.create_withdrawal(
        user_id=ctx.user_id,
        name=ctx.first_name,
        username=ctx.username,
        wallet=wallet,
        amount=min_w,
    )
    wid = req["wid"]
    inr_val = format_inr(min_w, rate)
    min_w_str = format_num(min_w)

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "✅ Withdrawal request sent!\n\n"
            f"💸 Amount: <b>{min_w_str} {coin_name}</b> ({currency}{inr_val})\n"
            f"💳 UPI ID: <code>{escape_html(wallet)}</code>\n"
            f"🆔 Request ID: <code>{wid}</code>\n\n"
            "⏳ Please wait while admin reviews your request."
        ),
        parse_mode="HTML",
    )

    if ctx.settings.owner_id and config.get("notify_owner_withdrawal", True):
        time_str = req["created_at"].strftime("%Y-%m-%d %H:%M:%S UTC")
        await ctx.tg.send_message(
            ctx.settings.owner_id,
            (
                "📤 <b>New Withdrawal Request</b>\n\n"
                f"👤 <b>Name:</b> {escape_html(ctx.first_name)}"
                f"\n🆔 <b>ID:</b> <code>{ctx.user_id}</code>"
                f"\n💰 <b>Amount:</b> {min_w_str} {coin_name} = {currency}{inr_val}"
                f"\n💳 <b>Wallet:</b> <code>{escape_html(wallet)}</code>"
                f"\n🔖 <b>Request ID:</b> <code>{wid}</code>"
                f"\n⏱ <b>Time:</b> {time_str}"
            ),
            parse_mode="HTML",
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "✅ Approve", "callback_data": f"/approve {wid}"},
                        {"text": "❌ Decline", "callback_data": f"/decline {wid}"},
                    ]
                ]
            },
        )
