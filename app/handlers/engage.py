"""User engagement handlers: /top leaderboard, /redeem promo codes, and /tasks offer wall."""

from __future__ import annotations

from typing import Any

from app.db import utc_now
from app.handlers.common import (
    BotContext,
    build_main_reply_keyboard,
    escape_html,
    format_num,
    format_user_link,
    render_dynamic_text,
    reply_keyboard,
)


async def handle_leaderboard(ctx: BotContext) -> None:
    """Display top 10 referrers sorted by referral count."""
    config = ctx.db.get_bot_config()
    if not config.get("leaderboard_enabled", True):
        await ctx.tg.send_message(ctx.chat_id, "🏆 Leaderboard is currently disabled.")
        return

    top = ctx.db.get_top_referrers(limit=10)
    coin_name = escape_html(config.get("coin_name") or "PTS")
    if not top:
        rows_txt = render_dynamic_text(config, "txt_leaderboard_empty", ctx=ctx)
    else:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for idx, u in enumerate(top):
            prefix = medals[idx] if idx < 3 else f"<b>#{idx + 1}</b>"
            link = format_user_link(
                int(u["telegram_id"]),
                str(u.get("first_name") or "User"),
                u.get("last_name"),
                u.get("username"),
            )
            refs = int(u.get("referral_count", 0) or 0)
            earned = format_num(float(u.get("referral_earned", 0.0) or 0.0))
            lines.append(f"{prefix} {link} — <b>{refs}</b> refs ({earned} {coin_name})")
        rows_txt = "\n".join(lines)

    txt = render_dynamic_text(config, "txt_leaderboard", ctx=ctx, leaderboard_rows=rows_txt)
    await ctx.tg.send_message(
        ctx.chat_id,
        txt,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=build_main_reply_keyboard(config, ctx.db.is_user_admin(ctx.user_id)),
    )


async def _process_redeem_code(ctx: BotContext, config: dict[str, Any], raw_code: str) -> None:
    code = raw_code.strip().upper()
    ok, reason, reward, new_bal = ctx.db.redeem_promo_code(ctx.user_id, code)
    if not ok:
        err_key = "txt_redeem_not_allowed" if reason == "not_allowed" else "txt_redeem_invalid"
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, err_key, ctx=ctx, promo_code=escape_html(code)),
            parse_mode="HTML",
        )
        return

    coin_name = escape_html(config.get("coin_name") or "PTS")
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        ctx.user_id,
        f"➕ Promo (<code>{escape_html(code)}</code>): <u>{format_num(reward)} {coin_name}</u> {ts}",
    )
    ctx.user_doc = ctx.db.get_user(ctx.user_id) or ctx.user_doc
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(
            config,
            "txt_redeem_success",
            ctx=ctx,
            promo_code=escape_html(code),
            amount=format_num(reward),
            balance=format_num(new_bal),
        ),
        parse_mode="HTML",
        reply_markup=build_main_reply_keyboard(config, ctx.db.is_user_admin(ctx.user_id)),
    )


async def handle_redeem(ctx: BotContext) -> None:
    """Redeem a promo code directly via `/redeem CODE` or prompt user for input."""
    config = ctx.db.get_bot_config()
    if not config.get("promo_codes_enabled", True):
        await ctx.tg.send_message(ctx.chat_id, "🎟 Promo codes are currently disabled.")
        return

    code_arg = ctx.args.strip()
    if code_arg:
        await _process_redeem_code(ctx, config, code_arg)
        return

    ctx.db.set_user_state(ctx.user_id, {"command": "/redeem"})
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_redeem_prompt", ctx=ctx),
        parse_mode="HTML",
        reply_markup=reply_keyboard([["⛔ Cancel"]]),
    )


async def handle_redeem_reply(ctx: BotContext) -> None:
    """Process a promo code typed in response to /redeem prompt."""
    config = ctx.db.get_bot_config()
    await _process_redeem_code(ctx, config, ctx.text)


async def handle_tasks(ctx: BotContext) -> None:
    """Display active offer-wall tasks with claim status."""
    config = ctx.db.get_bot_config()
    if not config.get("tasks_enabled", True):
        await ctx.tg.send_message(ctx.chat_id, "📋 Tasks are currently disabled.")
        return

    tasks: list[dict[str, Any]] = [
        t for t in list(config.get("tasks") or []) if isinstance(t, dict) and t.get("active", True)
    ]
    if not tasks:
        await ctx.tg.send_message(
            ctx.chat_id,
            render_dynamic_text(config, "txt_tasks_empty", ctx=ctx),
            parse_mode="HTML",
            reply_markup=build_main_reply_keyboard(config, ctx.db.is_user_admin(ctx.user_id)),
        )
        return

    completed = ctx.db.get_completed_task_ids(ctx.user_id)
    coin_name = escape_html(config.get("coin_name") or "PTS")
    lines = [render_dynamic_text(config, "txt_tasks_list", ctx=ctx), ""]
    kb_rows: list[list[str]] = []

    for idx, t in enumerate(tasks, start=1):
        tid = str(t.get("id") or f"task_{idx}")
        title = str(t.get("title") or f"Task {idx}")
        desc = str(t.get("description") or "").strip()
        url = str(t.get("url") or "").strip()
        reward = float(t.get("reward", 0.0) or 0.0)
        done = tid in completed
        status = "✅ Claimed" if done else f"🎁 +{format_num(reward)} {coin_name}"
        lines.append(f"{idx}. <b>{escape_html(title)}</b> — {status}")
        if desc:
            lines.append(f"   <i>{escape_html(desc)}</i>")
        if url and not done:
            lines.append(f'   🔗 <a href="{escape_html(url)}">Open Task Link</a>')

        if not done:
            kb_rows.append([f"✅ Claim: {title}"])

    kb_rows.append(["← Menu"])
    await ctx.tg.send_message(
        ctx.chat_id,
        "\n".join(lines),
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=reply_keyboard(kb_rows),
    )


async def handle_claim_task(ctx: BotContext) -> None:
    """Verify optional Telegram channel/group requirement and claim a one-time task reward."""
    config = ctx.db.get_bot_config()
    if not config.get("tasks_enabled", True):
        return

    arg = ctx.args.strip()
    tasks: list[dict[str, Any]] = list(config.get("tasks") or [])
    task = next(
        (
            t
            for t in tasks
            if isinstance(t, dict)
            and (str(t.get("id")) == arg or str(t.get("title") or "").strip().lower() == arg.lower())
        ),
        None,
    )
    if not task or not task.get("active", True):
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(ctx.callback_query_id, "Task not available.", show_alert=True)
        else:
            await ctx.tg.send_message(ctx.chat_id, "Task not available.")
        return

    tid = str(task.get("id") or "")

    check_chat = str(task.get("check_chat_id") or "").strip()
    if check_chat:
        target: int | str = int(check_chat) if check_chat.lstrip("-").isdigit() else check_chat
        res = await ctx.tg.get_chat_member(target, ctx.user_id)
        member = res.get("result") or {}
        status = member.get("status")
        is_member = status in {"creator", "administrator", "member"} or (
            status == "restricted" and bool(member.get("is_member"))
        )
        if not res.get("ok") or not is_member:
            if ctx.callback_query_id:
                await ctx.tg.answer_callback_query(
                    ctx.callback_query_id,
                    "Please complete/join the task chat first!",
                    show_alert=True,
                )
            return

    reward = float(task.get("reward", 0.0) or 0.0)
    ok, _new_bal = ctx.db.claim_task_reward(ctx.user_id, tid, reward)
    if not ok:
        if ctx.callback_query_id:
            await ctx.tg.answer_callback_query(ctx.callback_query_id, "Already claimed.", show_alert=True)
        return

    coin_name = escape_html(config.get("coin_name") or "PTS")
    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    ctx.db.add_user_history(
        ctx.user_id,
        f"➕ Task ({escape_html(task.get('title'))}): <u>{format_num(reward)} {coin_name}</u> {ts}",
    )
    if ctx.callback_query_id:
        await ctx.tg.answer_callback_query(ctx.callback_query_id)
    await ctx.tg.send_message(
        ctx.chat_id,
        render_dynamic_text(config, "txt_task_claimed", ctx=ctx, amount=format_num(reward)),
        parse_mode="HTML",
    )
