"""User-facing commands: /start, /help, /menu, /checkrefs, /getvideo, /bonus."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from urllib.parse import urlencode

from app.config import DEFAULT_WELCOME_MESSAGE
from app.db import utc_now
from app.handlers.common import (
    BotContext,
    escape_html,
    format_num,
    get_bot_username,
    parse_int_arg,
    render_template,
)


async def handle_start(ctx: BotContext, is_new: bool) -> None:
    """Handle /start [referrer_id], registering new users and crediting referrals."""
    config = ctx.db.get_bot_config()
    coin_name = str(config.get("coin_name") or "YEY")
    bot_name = str(config.get("bot_name") or "SoS Academy")

    if is_new and ctx.settings.owner_id and config.get("notify_owner_new_user", True):
        uname = f"@{escape_html(ctx.username)}" if ctx.username else "N/A"
        await ctx.tg.send_message(
            ctx.settings.owner_id,
            (
                f"🌎 <b>New {escape_html(bot_name)} User</b>\n"
                f"╰┈➤ Name: {escape_html(ctx.first_name)}\n"
                f"╰┈➤ ID: <code>{ctx.user_id}</code>\n"
                f"╰┈➤ Username: {uname}"
            ),
            parse_mode="HTML",
        )

    ref_id = parse_int_arg(ctx.args)
    if ref_id and ref_id != ctx.user_id:
        bonus = float(config.get("ref_bonus", 1.0))
        awarded, new_count = ctx.db.record_referral(ref_id, ctx.user_id, bonus)
        if awarded:
            await ctx.tg.send_message(
                ref_id,
                (
                    "🎉 You got a new referral!\n"
                    f"🪙 +{format_num(bonus)} {coin_name} Coin(s)\n\n"
                    f"Total referrals: {new_count}"
                ),
            )

    welcome_tpl = str(config.get("welcome_message") or DEFAULT_WELCOME_MESSAGE)
    welcome_text = render_template(
        welcome_tpl,
        bot_name=escape_html(bot_name),
        first_name=escape_html(ctx.first_name),
        coin_name=escape_html(coin_name),
        user_id=ctx.user_id,
    )
    await ctx.tg.send_message(ctx.chat_id, welcome_text, parse_mode="HTML")


async def handle_help(ctx: BotContext) -> None:
    """Show available user commands."""
    config = ctx.db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "YEY")
    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "🤖 <b>Available Commands</b>\n\n"
            "/start - Launch the bot\n"
            "/menu - Referral link &amp; video rewards\n"
            f"/bonus - Claim daily {coin_name} bonus\n"
            "/checkrefs - Check your referral count\n"
            "/getvideo - Unlock &amp; view video rewards\n"
            f"/balance - View your {coin_name} coin balance\n"
            "/setwallet - View or set your UPI ID\n"
            "/wallet - Set or update your UPI ID\n"
            "/withdraw - Request a withdrawal\n"
            "/report - Contact admin / report an issue"
        ),
        parse_mode="HTML",
    )


async def handle_menu(ctx: BotContext) -> None:
    """Send the referral menu with share link, referral count, and video unlock buttons."""
    config = ctx.db.get_bot_config()
    bot_username = await get_bot_username(ctx, config)
    ref_link = f"https://t.me/{bot_username}?start={ctx.user_id}"
    share_text = str(
        config.get("share_text") or "Check this cool non-monetary refer and earn bot"
    )
    query = urlencode({"url": ref_link, "text": share_text})
    share_link = f"https://t.me/share/url?{query}"

    keyboard: list[list[dict[str, str]]] = [
        [{"text": "Share My Referral Link", "url": share_link}],
        [{"text": "Check My Referrals", "callback_data": "/checkrefs"}],
    ]
    if config.get("video_rewards_enabled", True):
        keyboard.append([{"text": "Get My Video", "callback_data": "/getvideo"}])

    menu_msg = str(
        config.get("menu_message")
        or "Invite friends using your referral link to unlock the video."
    )
    await ctx.tg.send_message(
        ctx.chat_id,
        menu_msg,
        reply_markup={"inline_keyboard": keyboard},
    )


async def handle_checkrefs(ctx: BotContext) -> None:
    """Display the user's current referral progress."""
    count = int(ctx.user_doc.get("referral_count", 0))
    config = ctx.db.get_bot_config()
    video_links = config.get("video_links", [])
    total_links = len(video_links)
    max_refs = int(video_links[-1]["required"]) if video_links else 0

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            f"You have {count} of {max_refs} referral(s).\n\n"
            f"Bot has {total_links} reward link(s) configured."
        ),
    )


async def handle_getvideo(ctx: BotContext) -> None:
    """Send unlocked protected video links and auto-delete them after delay."""
    config = ctx.db.get_bot_config()
    if not config.get("video_rewards_enabled", True):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ Video rewards are currently disabled by admin."
        )
        return

    count = int(ctx.user_doc.get("referral_count", 0))
    unlocked_index = int(ctx.user_doc.get("unlocked_video_index", 0))
    video_links: list[dict[str, object]] = config.get("video_links", [])
    protect = bool(config.get("protect_video_content", True))

    if not video_links:
        await ctx.tg.send_message(
            ctx.chat_id, "📭 No video rewards are configured yet."
        )
        return

    protected_message_ids: list[int] = []

    if unlocked_index > 0:
        lines = ["<b>Your Unlocked Videos:</b>\n"]
        for i in range(min(unlocked_index, len(video_links))):
            item = video_links[i]
            title = escape_html(item.get("title") or f"Your refered video reward{i + 1}")
            link = escape_html(item["link"])
            lines.append(f'• <a href="{link}">{title}</a>')
        resp = await ctx.tg.send_message(
            ctx.chat_id,
            "\n".join(lines),
            parse_mode="HTML",
            protect_content=protect,
        )
        msg_id = (resp.get("result") or {}).get("message_id")
        if msg_id:
            protected_message_ids.append(int(msg_id))

    if unlocked_index < len(video_links) and count >= int(
        video_links[unlocked_index]["required"]
    ):
        next_video = video_links[unlocked_index]
        resp = await ctx.tg.send_message(
            ctx.chat_id,
            f"Congrats! You've unlocked a new video:\n{next_video['link']}",
            protect_content=protect,
        )
        msg_id = (resp.get("result") or {}).get("message_id")
        if msg_id:
            protected_message_ids.append(int(msg_id))
        ctx.db.increment_unlocked_video(ctx.user_id, unlocked_index + 1)
    elif unlocked_index < len(video_links):
        needed = int(video_links[unlocked_index]["required"]) - count
        await ctx.tg.send_message(
            ctx.chat_id,
            f"You need <b>{needed}</b> more referral(s) to unlock the next video.",
            parse_mode="HTML",
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            "You've unlocked <b>all available videos!</b>",
            parse_mode="HTML",
        )

    delay = max(0, int(config.get("video_delete_seconds", 5)))
    if protected_message_ids and delay > 0:
        delete_at = utc_now() + timedelta(seconds=delay)
        for mid in protected_message_ids:
            ctx.db.add_pending_delete(ctx.chat_id, mid, delete_at)

        if delay <= 6:
            await asyncio.sleep(delay)
            for mid in protected_message_ids:
                await ctx.tg.delete_message(ctx.chat_id, mid)
                ctx.db.remove_pending_delete(ctx.chat_id, mid)


async def handle_bonus(ctx: BotContext) -> None:
    """Claim the configurable daily coin bonus."""
    config = ctx.db.get_bot_config()
    if not config.get("daily_bonus_enabled", True):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ Daily bonus is currently disabled by admin."
        )
        return

    coin_name = escape_html(config.get("coin_name") or "YEY")
    bonus_amount = float(config.get("bonus", 10.0))
    if bonus_amount <= 0:
        bonus_amount = 10.0
    cooldown_hours = float(config.get("bonus_cooldown_hours", 24.0))

    claimed, new_balance, remaining_secs = ctx.db.claim_daily_bonus(
        ctx.user_id, bonus_amount, cooldown_hours=cooldown_hours
    )
    if not claimed:
        h, rem = divmod(remaining_secs, 3600)
        m, s = divmod(rem, 60)
        await ctx.tg.send_message(
            ctx.chat_id,
            (
                "<b>📛 Bonus Already Claimed!</b>\n\n"
                f"▶️ Come back in ⏳ {h}h {m}m {s}s to claim again."
            ),
            parse_mode="HTML",
        )
        return

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "🎉 <b>Bonus Claimed!</b>\n\n"
            f"You've received <b>{format_num(bonus_amount)}</b> {coin_name} Coin(s) today.\n"
            f"💰 Current Balance: <b>{format_num(new_balance)}</b> {coin_name}"
        ),
        parse_mode="HTML",
    )
