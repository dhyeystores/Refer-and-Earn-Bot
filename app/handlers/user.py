"""User-facing monetary commands: /start, /homeMenu, /joined, /bonus, /referral, /help."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from urllib.parse import urlencode

from app.config import DEFAULT_COMMAND_TEXTS, DEFAULT_WELCOME_MESSAGE
from app.db import utc_now
from app.handlers.common import (
    BotContext,
    check_required_channel,
    ensure_commands_synced,
    escape_html,
    format_num,
    format_user_link,
    get_admin_log_target,
    get_bot_username,
    parse_int_arg,
    render_dynamic_text,
    render_template,
    resolve_log_target,
    verify_membership_channels,
    verify_membership_for_user,
)


async def finalize_pending_referral_and_notify(
    ctx: BotContext, config: dict
) -> None:
    """Credit the pending referrer if referral & force-sub conditions are satisfied."""
    user = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    pending_ref = user.get("pending_referrer_id")
    if not pending_ref or user.get("is_referred"):
        return

    per_refer = float(config.get("ref_bonus", 5.0))
    ref_id_int = int(pending_ref)

    if config.get("referral_require_referrer_fsub", False):
        unjoined_ref, _ = await verify_membership_for_user(
            ctx.db, ctx.tg, ref_id_int, config
        )
        if unjoined_ref:
            ctx.db.users.update_one(
                {"telegram_id": ctx.user_id},
                {"$set": {"is_referred": True, "pending_referrer_id": None}},
            )
            await ctx.tg.send_message(
                ref_id_int,
                render_dynamic_text(
                    config,
                    "txt_referral_missed_fsub",
                    per_refer=format_num(per_refer),
                ),
                parse_mode="HTML",
            )
            return

    awarded, ref_id, new_count = ctx.db.finalize_referral(ctx.user_id, per_refer)
    if not awarded or not ref_id:
        return

    referred_link = format_user_link(
        ctx.user_id, ctx.first_name, ctx.last_name, ctx.username
    )
    msg = render_dynamic_text(
        config,
        "txt_referral_earned",
        ctx=ctx,
        per_refer=format_num(per_refer),
        referred_link=referred_link,
        total_referrals=new_count,
    )
    await ctx.tg.send_message(
        ref_id, msg, parse_mode="HTML", disable_web_page_preview=True
    )

    coin_name = escape_html(config.get("coin_name") or "PTS")
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        ref_id,
        f"➕ Referral ({referred_link}): <u>{format_num(per_refer)} {coin_name}</u> {ts}",
    )

    if str(config.get("log_chat_id") or "").strip():
        log_chat, log_thread = get_admin_log_target(config)
        if log_chat:
            await ctx.tg.send_message(
                log_chat,
                (
                    "🤝 <b>Referral Credited</b>\n"
                    f"• Referrer ID: <code>{ref_id}</code> (total: {new_count})\n"
                    f"• Referred: {referred_link} (<code>{ctx.user_id}</code>)\n"
                    f"• Reward: <b>{format_num(per_refer)} {coin_name}</b>"
                ),
                parse_mode="HTML",
                disable_web_page_preview=True,
                message_thread_id=log_thread,
            )


async def handle_home_menu(
    ctx: BotContext, show_welcome: bool = False, edit: bool = False
) -> None:
    """Send or edit a clean inline main menu card using dynamic button labels."""
    config = ctx.db.get_bot_config()
    texts = config.get("texts") or DEFAULT_COMMAND_TEXTS

    def btn(key: str) -> str:
        return str(texts.get(key) or DEFAULT_COMMAND_TEXTS[key])

    inline_kb: list[list[dict[str, str]]] = [
        [
            {"text": btn("btn_profile"), "callback_data": "/profile"},
            {"text": btn("btn_bonus"), "callback_data": "/bonus"},
        ],
        [
            {"text": btn("btn_referral"), "callback_data": "/referral"},
            {"text": btn("btn_withdraw"), "callback_data": "/withdraw"},
        ],
        [
            {"text": btn("btn_support"), "callback_data": "/support"},
            {"text": btn("btn_statistics"), "callback_data": "/statistics"},
        ],
    ]
    engage_row: list[dict[str, str]] = []
    if config.get("tasks_enabled", True):
        engage_row.append({"text": btn("btn_tasks"), "callback_data": "/tasks"})
    if config.get("promo_codes_enabled", True):
        engage_row.append({"text": btn("btn_redeem"), "callback_data": "/redeem"})
    if engage_row:
        inline_kb.append(engage_row)
    if config.get("leaderboard_enabled", True):
        inline_kb.append([{"text": btn("btn_leaderboard"), "callback_data": "/top"}])
    if ctx.db.is_user_admin(ctx.user_id):
        inline_kb.append([{"text": btn("btn_admin_panel"), "callback_data": "/admin"}])

    if show_welcome:
        bot_name = str(config.get("bot_name") or "Refer & Earn Bot")
        coin_name = str(config.get("coin_name") or "PTS")
        currency_symbol = str(config.get("currency_symbol") or "₹")
        rate = float(config.get("coin_to_inr_rate", 1.0))
        wallet_type = str(config.get("wallet_type") or "UPI ID")
        bal = float(ctx.user_doc.get("balance", 0.0))
        per_refer = float(config.get("ref_bonus", 5.0))
        welcome_tpl = str(config.get("welcome_message") or DEFAULT_WELCOME_MESSAGE)
        text = render_template(
            welcome_tpl,
            bot_name=escape_html(bot_name),
            first_name=escape_html(ctx.first_name),
            coin_name=escape_html(coin_name),
            currency_symbol=escape_html(currency_symbol),
            fiat_value=format_num(bal * rate),
            balance=format_num(bal),
            per_refer=format_num(per_refer),
            wallet_type=escape_html(wallet_type),
            user_id=ctx.user_id,
        )
    else:
        text = render_dynamic_text(config, "txt_menu_welcome", ctx=ctx)

    markup = {"inline_keyboard": inline_kb}
    if edit and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id, ctx.message_id, text, parse_mode="HTML", reply_markup=markup
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id, text, parse_mode="HTML", reply_markup=markup
        )


async def award_welcome_bonus_if_eligible(
    ctx: BotContext, config: dict
) -> None:
    """Award one-time welcome bonus immediately when enabled."""
    if not config.get("welcome_bonus_enabled", True):
        return
    wb_amount = float(config.get("welcome_bonus", 5.0))
    claimed_wb, _ = ctx.db.claim_welcome_bonus(ctx.user_id, wb_amount)
    if not claimed_wb:
        return
    coin_name = escape_html(config.get("coin_name") or "PTS")
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        ctx.user_id,
        f"➕ Welcome Bonus: <u>{format_num(wb_amount)} {coin_name}</u> {ts}",
    )
    ctx.user_doc = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_welcome_bonus", ctx=ctx),
        parse_mode="HTML",
    )


async def handle_start(ctx: BotContext, is_new: bool) -> None:
    """Handle /start [referrer_id], auto-sync commands, check channels, and track referrals."""
    config = ctx.db.get_bot_config()
    await ensure_commands_synced(ctx.db, ctx.tg, ctx.settings, config)
    bot_name = str(config.get("bot_name") or "Refer & Earn Bot")

    if is_new and config.get("notify_owner_new_user", True):
        log_chat, log_thread = get_admin_log_target(
            config, fallback_chat_id=ctx.settings.owner_id
        )
        if log_chat:
            uname = f"@{escape_html(ctx.username)}" if ctx.username else "N/A"
            await ctx.tg.send_message(
                log_chat,
                (
                    f"🌎 <b>New {escape_html(bot_name)} User</b>\n"
                    f"╰┈➤ Name: {escape_html(ctx.first_name)}\n"
                    f"╰┈➤ ID: <code>{ctx.user_id}</code>\n"
                    f"╰┈➤ Username: {uname}"
                ),
                parse_mode="HTML",
                message_thread_id=log_thread,
            )

    ref_id = parse_int_arg(ctx.args)
    ref_status = ""
    if ref_id:
        ref_status = ctx.db.set_pending_referrer(ctx.user_id, ref_id)

    from app.handlers.verify import check_account_profile, run_verification_gate

    if not await check_account_profile(ctx, config):
        return

    # Award one-time welcome bonus immediately without requiring fsub or verification
    await award_welcome_bonus_if_eligible(ctx, config)

    if ref_id:
        if ref_status == "self":
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_referral_self", ctx=ctx),
                parse_mode="HTML",
            )
        elif ref_status == "already":
            await ctx.tg.send_message(
                ctx.chat_id,
                render_dynamic_text(config, "txt_referral_already", ctx=ctx),
                parse_mode="HTML",
            )
        elif ref_status == "ok":
            if not config.get("referral_require_referred_fsub", True):
                await finalize_pending_referral_and_notify(ctx, config)
            elif config.get("membership_channels") and config.get("force_sub_enabled", True):
                referred_link = format_user_link(
                    ctx.user_id, ctx.first_name, ctx.last_name, ctx.username
                )
                await ctx.tg.send_message(
                    ref_id,
                    render_dynamic_text(
                        config,
                        "txt_referral_pending_join",
                        ctx=ctx,
                        referred_link=referred_link,
                    ),
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )

    if not await check_required_channel(ctx, config):
        return

    if not await run_verification_gate(ctx, config):
        return

    await handle_home_menu(ctx, show_welcome=True)
    await finalize_pending_referral_and_notify(ctx, config)


async def handle_joined(ctx: BotContext) -> None:
    """Verify channel membership when user taps '✅ Joined'."""
    config = ctx.db.get_bot_config()
    from app.handlers.verify import check_account_profile, run_verification_gate

    if not await check_account_profile(ctx, config):
        return
    unjoined, admin_errors = await verify_membership_channels(ctx, config)
    if admin_errors:
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(
                ctx.callback_query_id,
                "Bot is not admin in: " + ", ".join(admin_errors),
                show_alert=True,
            )
        return

    if unjoined:
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(
                ctx.callback_query_id,
                "Please join first: " + ", ".join(e["title"] for e in unjoined),
                show_alert=True,
            )
        return

    if ctx.message_id:
        await ctx.tg.delete_message(ctx.chat_id, ctx.message_id)

    if not await run_verification_gate(ctx, config):
        return

    await handle_home_menu(ctx, show_welcome=True)
    await finalize_pending_referral_and_notify(ctx, config)


async def handle_help(ctx: BotContext) -> None:
    """Show available user commands dynamically."""
    config = ctx.db.get_bot_config()
    await get_bot_username(ctx, config)
    config = ctx.db.get_bot_config()
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_help", ctx=ctx),
        parse_mode="HTML",
    )


async def handle_referral(ctx: BotContext, edit: bool = False) -> None:
    """Display referral stats, per-refer reward, earned points, and copy/share link."""
    config = ctx.db.get_bot_config()
    bot_username = await get_bot_username(ctx, config)
    ref_link = f"https://t.me/{bot_username}?start={ctx.user_id}"
    share_text = str(
        config.get("share_text") or "Join this Refer & Earn bot and start earning!"
    )
    share_url = f"https://t.me/share/url?{urlencode({'url': ref_link, 'text': share_text})}"

    txt = render_dynamic_text(config, "txt_referral", ctx=ctx, ref_link=ref_link)
    buttons: list[list[dict[str, Any]]] = [
        [
            {"text": "📤 Share Link", "url": share_url},
            {"text": "👥 Recent Invites", "callback_data": "/checkReferralList"},
        ],
        [{"text": "← Menu", "callback_data": "/homeMenu back"}],
    ]
    if config.get("video_rewards_enabled"):
        buttons.insert(1, [{"text": "🎬 Video Rewards", "callback_data": "/getvideo"}])

    if edit and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id,
            ctx.message_id,
            txt,
            parse_mode="HTML",
            reply_markup={"inline_keyboard": buttons},
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id,
            txt,
            parse_mode="HTML",
            reply_markup={"inline_keyboard": buttons},
        )


async def handle_check_referral_list(ctx: BotContext) -> None:
    """Show the user's 10 most recent referred users."""
    config = ctx.db.get_bot_config()
    refs = ctx.db.get_recent_referrals(ctx.user_id, limit=10)
    if not refs:
        list_txt = render_dynamic_text(config, "txt_referral_list_empty", ctx=ctx)
    else:
        lines = []
        for idx, u in enumerate(refs, start=1):
            link = format_user_link(
                int(u["telegram_id"]),
                str(u.get("first_name") or "User"),
                u.get("last_name"),
                u.get("username"),
            )
            lines.append(f"{idx}. {link}")
        list_txt = "\n\n".join(lines)

    txt = render_dynamic_text(
        config, "txt_referral_list", ctx=ctx, referral_list=list_txt
    )
    markup = {"inline_keyboard": [[{"text": "← Back", "callback_data": "/referral back"}]]}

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


async def handle_bonus(ctx: BotContext) -> None:
    """Claim the configurable periodic points bonus."""
    config = ctx.db.get_bot_config()
    if not config.get("daily_bonus_enabled", True):
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_bonus_disabled", ctx=ctx),
            parse_mode="HTML",
        )
        return

    bonus_amount = float(config.get("bonus", 10.0))
    if bonus_amount <= 0:
        bonus_amount = 10.0
    cooldown_hours = float(config.get("bonus_cooldown_hours", 24.0))
    streak_enabled = bool(config.get("streak_bonus_enabled", True))
    streak_step = float(config.get("streak_bonus_step", 2.0))
    streak_max = int(config.get("streak_max_days", 7) or 7)

    claimed, new_balance, remaining_secs, streak, total_awarded = (
        ctx.db.claim_daily_bonus_with_streak(
            ctx.user_id,
            bonus_amount,
            cooldown_hours=cooldown_hours,
            streak_enabled=streak_enabled,
            streak_step=streak_step,
            streak_max_days=streak_max,
        )
    )
    if not claimed:
        h, rem = divmod(remaining_secs, 3600)
        m, s = divmod(rem, 60)
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(
                config,
                "txt_bonus_cooldown",
                ctx=ctx,
                wait_hours=h,
                wait_minutes=m,
                wait_seconds=s,
            ),
            parse_mode="HTML",
        )
        return

    coin_name = escape_html(config.get("coin_name") or "PTS")
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        ctx.user_id,
        f"➕ Bonus (Day {streak}): <u>{format_num(total_awarded)} {coin_name}</u> {ts}",
    )

    msg_txt = render_dynamic_text(
        config,
        "txt_bonus_claimed",
        ctx=ctx,
        bonus=format_num(total_awarded),
        balance=format_num(new_balance),
    )
    if streak_enabled and streak > 1:
        extra = total_awarded - bonus_amount
        msg_txt += f"\n\n🔥 <b>Streak: Day {streak}</b> (+{format_num(extra)} {coin_name} streak reward)"

    await ctx.tg.send_message(
        ctx.chat_id,
        msg_txt,
        parse_mode="HTML",
        reply_markup={"inline_keyboard": [[{"text": "← Menu", "callback_data": "/homeMenu back"}]]},
    )

    public_raw = str(config.get("public_log_channel") or "").strip() or str(
        config.get("log_chat_id") or ""
    ).strip()
    if public_raw and config.get("do_log_bonus"):
        pub_chat, pub_thread = resolve_log_target(
            public_raw, default_thread_id=config.get("log_topic_id")
        )
        if pub_chat:
            bot_username = await get_bot_username(ctx, config)
            full_name = f"{ctx.first_name} {ctx.last_name or ''}".strip() or ctx.first_name
            await ctx.tg.send_message(
                pub_chat,
                (
                    "🎁 <b>New User Claimed Bonus</b>\n\n"
                    f"👤 <b>User:</b> {escape_html(full_name)}\n"
                    f"💰 <b>Amount:</b> {format_num(bonus_amount)} {coin_name}"
                ),
                parse_mode="HTML",
                reply_markup={
                    "inline_keyboard": [[{"text": "🤖 Bot", "url": f"https://t.me/{bot_username}"}]]
                },
                message_thread_id=pub_thread,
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
    """Send unlocked protected video links if video rewards are enabled."""
    config = ctx.db.get_bot_config()
    if not config.get("video_rewards_enabled", False):
        await ctx.tg.send_message(
            ctx.chat_id, "⛔ Video rewards are currently disabled by admin."
        )
        return

    count = int(ctx.user_doc.get("referral_count", 0))
    unlocked_index = int(ctx.user_doc.get("unlocked_video_index", 0))
    video_links: list[dict[str, object]] = config.get("video_links", [])
    protect = bool(config.get("protect_video_content", True))

    if not video_links:
        await ctx.tg.send_message(ctx.chat_id, "📭 No video rewards are configured yet.")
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
