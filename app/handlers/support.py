"""Support, interactive FAQs, and statistics handlers."""

from __future__ import annotations

from typing import Any

from app.handlers.common import (
    BotContext,
    escape_html,
    format_num,
    get_admin_log_target,
    get_bot_username,
    parse_int_arg,
    render_dynamic_text,
    render_template,
    require_admin,
)


async def handle_report_prompt(ctx: BotContext, edit: bool = False) -> None:
    """Prompt the user to describe their issue or query for the admin."""
    config = ctx.db.get_bot_config()
    ctx.db.set_user_state(ctx.user_id, {"command": "/report"})
    txt = render_dynamic_text(config, "txt_support_prompt", ctx=ctx)
    markup = {
        "inline_keyboard": [
            [
                {"text": "❓ FAQs", "callback_data": "/FAQs edit"},
                {"text": "← Menu", "callback_data": "/homeMenu back"},
            ]
        ]
    }

    if edit and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id, ctx.message_id, txt, parse_mode="HTML", reply_markup=markup
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id, txt, parse_mode="HTML", reply_markup=markup
        )


async def handle_report_reply(ctx: BotContext) -> None:
    """Forward the user's report message to the owner with a quick reply button."""
    config = ctx.db.get_bot_config()
    target_chat, target_thread = get_admin_log_target(
        config, fallback_chat_id=ctx.settings.owner_id, prefer_private_channel=True
    )
    if target_chat and ctx.message_id:
        await ctx.tg.copy_message(
            chat_id=target_chat,
            from_chat_id=ctx.chat_id,
            message_id=ctx.message_id,
            message_thread_id=target_thread,
            reply_markup={
                "inline_keyboard": [
                    [
                        {
                            "text": "↩️ Reply Him/Her",
                            "callback_data": f"/reply {ctx.user_id}",
                        }
                    ]
                ]
            },
        )
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_support_sent", ctx=ctx),
        parse_mode="HTML",
    )


async def handle_faqs(ctx: BotContext) -> None:
    """Display interactive FAQs configured dynamically in MongoDB."""
    config = ctx.db.get_bot_config()
    faqs: list[dict[str, Any]] = list(config.get("faqs") or [])
    arg = ctx.args.strip()

    if arg and arg != "edit":
        try:
            idx = int(arg)
            item = faqs[idx]
        except (ValueError, IndexError):
            idx = -1
            item = None
        if item is not None:
            q = escape_html(item.get("question") or "")
            a_raw = str(item.get("answer") or "")
            a = render_template(
                a_raw,
                bot_name=escape_html(config.get("bot_name") or "Refer & Earn Bot"),
                coin_name=escape_html(config.get("coin_name") or "PTS"),
                wallet_type=escape_html(config.get("wallet_type") or "UPI ID"),
                bonus=format_num(float(config.get("bonus", 10.0))),
                bonus_interval=format_num(float(config.get("bonus_cooldown_hours", 24.0))),
                min_withdraw=format_num(float(config.get("min_withdraw", 50.0))),
            )
            txt = f"<b>Frequently Asked Questions (FAQs)</b>\n\n➡️ <b>{q}</b>\n\n<b>Answer:</b> {a}"
            markup = {"inline_keyboard": [[{"text": "← Back", "callback_data": "/FAQs edit"}]]}
            if ctx.is_callback and ctx.message_id:
                await ctx.tg.edit_message_text(
                    ctx.chat_id, ctx.message_id, txt, parse_mode="HTML", reply_markup=markup
                )
            else:
                await ctx.tg.send_message(
                    ctx.chat_id, txt, parse_mode="HTML", reply_markup=markup
                )
            return

    buttons = [
        [{"text": f"{i + 1}. {f.get('question', '')}", "callback_data": f"/FAQs {i}"}]
        for i, f in enumerate(faqs)
    ]
    buttons.append([{"text": "← Back", "callback_data": "/support edit"}])
    txt = "<b>FAQs</b>"
    markup = {"inline_keyboard": buttons}

    if arg == "edit" and ctx.message_id:
        await ctx.tg.edit_message_text(
            ctx.chat_id, ctx.message_id, txt, parse_mode="HTML", reply_markup=markup
        )
    else:
        await ctx.tg.send_message(
            ctx.chat_id, txt, parse_mode="HTML", reply_markup=markup
        )


async def handle_reply_command(ctx: BotContext) -> None:
    """Start an admin reply flow targeting a specific user ID."""
    if not await require_admin(ctx):
        return
    target_id = parse_int_arg(ctx.args)
    if not target_id:
        await ctx.tg.send_message(ctx.chat_id, "❗ Usage: /reply <user_id>")
        return

    ctx.db.set_user_state(
        ctx.user_id, {"command": "/reply_2", "target_id": target_id}
    )
    await ctx.tg.send_message(ctx.chat_id, "Solve the User's Query : ")


async def handle_reply_2(ctx: BotContext, state: dict) -> None:
    """Send the admin's reply message back to the reporting user."""
    target_id = state.get("target_id")
    if not target_id or not ctx.message_id:
        await ctx.tg.send_message(ctx.chat_id, "❌ Missing target user or message.")
        return

    await ctx.tg.copy_message(
        chat_id=int(target_id),
        from_chat_id=ctx.chat_id,
        message_id=ctx.message_id,
    )
    await ctx.tg.send_message(ctx.chat_id, "Sent!!")


async def handle_statistics(ctx: BotContext) -> None:
    """Display public monetary statistics dynamically."""
    config = ctx.db.get_bot_config()
    bot_username = await get_bot_username(ctx, config)
    config = ctx.db.get_bot_config()
    total_users = ctx.db.count_users()
    total_withdrawn = format_num(float(config.get("total_withdrawn", 0.0)))
    total_referrals = int(ctx.db.referrals.count_documents({}))

    txt = render_dynamic_text(
        config,
        "txt_statistics",
        ctx=ctx,
        bot_username=escape_html(bot_username),
        total_users=total_users,
        total_withdrawn=total_withdrawn,
        total_referrals=total_referrals,
    )
    await ctx.tg.send_message(ctx.chat_id, txt, parse_mode="HTML")


async def handle_stats(ctx: BotContext) -> None:
    """Display owner live request stats, or public statistics for non-owners."""
    if not (ctx.settings.owner_id and ctx.user_id == ctx.settings.owner_id):
        await handle_statistics(ctx)
        return

    config = ctx.db.get_bot_config()
    total_requests = int(config.get("total_requests", 0))
    total_length = int(config.get("total_message_length", 0))
    my_requests = int(ctx.user_doc.get("request_count", 0))
    total_users = ctx.db.count_users()
    total_withdrawn = format_num(float(config.get("total_withdrawn", 0.0)))
    coin_name = escape_html(config.get("coin_name") or "PTS")
    powered_text = escape_html(config.get("powered_by_text") or "Dhyey Stores")
    powered_url = escape_html(config.get("powered_by_url") or "https://t.me/dhyeygotyou")

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "<b>📊 Bot Live Stats</b>\n\n"
            f"→ Total Requests: {total_requests}\n"
            f"→ Your Requests: {my_requests}\n"
            f"→ Total Users: {total_users}\n"
            f"→ Total Withdrawn: {total_withdrawn} {coin_name}\n"
            "→ Request Limit: Unlimited\n"
            f"→ Message Length: {total_length}\n\n"
            f'<b>★ BOT Powered by</b> <a href="{powered_url}">{powered_text}</a>'
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_to_message_id=ctx.message_id if not ctx.is_callback else None,
    )
