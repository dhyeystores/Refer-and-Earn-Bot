"""Support, reporting, and statistics handlers."""

from __future__ import annotations

from app.handlers.common import (
    BotContext,
    escape_html,
    parse_int_arg,
    require_admin,
    require_owner,
)


async def handle_report_prompt(ctx: BotContext) -> None:
    """Prompt the user to describe their issue or query for the admin."""
    ctx.db.set_user_state(ctx.user_id, {"command": "/report"})
    await ctx.tg.send_message(ctx.chat_id, "How can we help you?")


async def handle_report_reply(ctx: BotContext) -> None:
    """Forward the user's report message to the owner with a quick reply button."""
    if ctx.settings.owner_id and ctx.message_id:
        await ctx.tg.copy_message(
            chat_id=ctx.settings.owner_id,
            from_chat_id=ctx.chat_id,
            message_id=ctx.message_id,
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
        "⚠️ <b>The Report has been sent to the admin</b>",
        parse_mode="HTML",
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


async def handle_stats(ctx: BotContext) -> None:
    """Display live bot statistics to the owner."""
    if not await require_owner(ctx):
        return

    config = ctx.db.get_bot_config()
    total_requests = int(config.get("total_requests", 0))
    total_length = int(config.get("total_message_length", 0))
    my_requests = int(ctx.user_doc.get("request_count", 0))
    total_users = ctx.db.count_users()
    powered_text = escape_html(config.get("powered_by_text") or "Dhyey Stores")
    powered_url = escape_html(config.get("powered_by_url") or "https://t.me/dhyeygotyou")

    await ctx.tg.send_message(
        ctx.chat_id,
        (
            "<b>📊 Bot Live Stats</b>\n\n"
            f"→ Total Requests: {total_requests}\n"
            f"→ Your Requests: {my_requests}\n"
            f"→ Total Users: {total_users}\n"
            "→ Request Limit: Unlimited\n"
            f"→ Message Length: {total_length}\n\n"
            f'<b>★ BOT Powered by</b> <a href="{powered_url}">{powered_text}</a>'
        ),
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_to_message_id=ctx.message_id if not ctx.is_callback else None,
    )
