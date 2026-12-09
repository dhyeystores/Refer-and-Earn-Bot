"""FastAPI webhook and Web Admin Panel application for Vercel serverless deployment."""

from __future__ import annotations

import hmac
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode

_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from app.auth import verify_ip_verify_token
from app.config import Settings, get_settings
from app.db import BotDatabase, get_mongo_database
from app.handlers.common import (
    BotContext,
    ensure_commands_synced,
    escape_html,
    get_admin_log_target,
    render_dynamic_text,
)
from app.handlers.router import cleanup_due_deletes, process_update
from app.handlers.verify import complete_verification_flow
from app.telegram import TelegramClient
from app.web_admin import get_db, get_tg_client, router as web_admin_router


class VercelRewritePathMiddleware:
    """Restore original request path when Vercel rewrites traffic to /api/index.py."""

    def __init__(self, asgi_app: Callable[..., Any]) -> None:
        self.asgi_app = asgi_app

    async def __call__(
        self, scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]
    ) -> None:
        if scope.get("type") in {"http", "websocket"}:
            raw_qs = scope.get("query_string", b"").decode("latin-1")
            pairs = parse_qsl(raw_qs, keep_blank_values=True)
            restored_path: str | None = None
            filtered_pairs: list[tuple[str, str]] = []
            for key, val in pairs:
                if key == "__path" and restored_path is None:
                    restored_path = val if val.startswith("/") else f"/{val}"
                else:
                    filtered_pairs.append((key, val))

            if restored_path is not None:
                scope = dict(scope)
                scope["path"] = restored_path
                scope["raw_path"] = restored_path.encode("utf-8")
                scope["query_string"] = urlencode(filtered_pairs).encode("latin-1")

        await self.asgi_app(scope, receive, send)


app = FastAPI(title="Refer and Earn Telegram Bot", version="2.1.0")
app.add_middleware(VercelRewritePathMiddleware)
app.include_router(web_admin_router)


def _extract_base_url(request: Request) -> str:
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
    if forwarded_host:
        return f"{forwarded_proto}://{forwarded_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


@app.get("/")
async def root() -> dict[str, str]:
    """Basic service health endpoint."""
    return {"status": "ok", "service": "refer-and-earn-bot", "admin_panel": "/admin"}


@app.get("/api/health")
async def health_check(db: BotDatabase = Depends(get_db)) -> dict[str, str]:
    """Verify FastAPI and MongoDB Atlas connectivity."""
    try:
        ok = db.ping()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database error: {exc}") from exc
    if not ok:
        raise HTTPException(status_code=503, detail="Database ping failed")
    return {"status": "healthy", "database": "connected"}


async def _handle_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None,
    settings: Settings,
    db: BotDatabase,
    tg: TelegramClient,
) -> dict[str, bool]:
    if settings.webhook_secret:
        provided = x_telegram_bot_api_secret_token or ""
        if not hmac.compare_digest(provided, settings.webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid webhook secret")

    base_url = _extract_base_url(request)
    if base_url.startswith("https://"):
        config = db.get_bot_config()
        if config.get("public_base_url") != base_url:
            db.update_bot_config({"public_base_url": base_url})

    update: dict[str, Any] = await request.json()
    await process_update(update, db, tg, settings, public_base_url=base_url)
    return {"ok": True}


@app.post("/api/webhook")
async def telegram_webhook_api(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, bool]:
    """Primary Telegram webhook endpoint."""
    return await _handle_webhook(
        request, x_telegram_bot_api_secret_token, settings, db, tg
    )


@app.post("/webhook")
async def telegram_webhook_alias(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, bool]:
    """Alias Telegram webhook endpoint."""
    return await _handle_webhook(
        request, x_telegram_bot_api_secret_token, settings, db, tg
    )


@app.get("/api/setup-webhook")
async def setup_webhook(
    request: Request,
    secret: str | None = Query(default=None),
    x_webhook_secret: str | None = Header(default=None),
    drop_pending: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Register this deployment's /api/webhook URL with Telegram."""
    if not settings.webhook_secret:
        raise HTTPException(
            status_code=403,
            detail="Set WEBHOOK_SECRET in environment variables before using /api/setup-webhook.",
        )

    provided = x_webhook_secret or secret or ""
    if not hmac.compare_digest(provided, settings.webhook_secret):
        raise HTTPException(status_code=401, detail="Unauthorized")

    base_url = _extract_base_url(request)
    db.update_bot_config({"public_base_url": base_url})
    webhook_url = f"{base_url}/api/webhook"
    result = await tg.set_webhook(
        webhook_url,
        secret_token=settings.webhook_secret,
        drop_pending_updates=drop_pending,
    )
    cmd_sync = await ensure_commands_synced(db, tg, settings, force=True)
    return {
        "webhook_url": webhook_url,
        "telegram_response": result,
        "commands_sync": cmd_sync,
    }


@app.get("/api/cron/cleanup")
async def cron_cleanup(
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, int]:
    """Delete any expired auto-delete messages stored in pending_deletes."""
    deleted = await cleanup_due_deletes(db, tg)
    return {"deleted": deleted}


def _render_verify_html(title: str, message: str, bot_url: str = "", ok: bool = True) -> str:
    badge_color = "#10b981" if ok else "#ef4444"
    btn_html = (
        f'<a href="{escape_html(bot_url)}" style="display:inline-block;margin-top:18px;'
        "padding:12px 22px;background:#6366f1;color:#fff;text-decoration:none;"
        'border-radius:10px;font-weight:600">Return to Telegram</a>'
        if bot_url
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{escape_html(title)}</title>
</head>
<body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#0b1020;color:#eef2ff;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;padding:24px;">
  <div style="max-width:420px;width:100%;background:#121933;border:1px solid #27325c;border-radius:16px;padding:28px;text-align:center;">
    <div style="width:48px;height:48px;margin:0 auto 14px;border-radius:999px;background:{badge_color}22;color:{badge_color};display:flex;align-items:center;justify-content:center;font-size:24px;font-weight:700;">{"✓" if ok else "!"}</div>
    <h1 style="margin:0 0 10px;font-size:20px;">{escape_html(title)}</h1>
    <p style="margin:0;color:#94a3b8;font-size:14px;line-height:1.5;">{escape_html(message)}</p>
    {btn_html}
  </div>
</body>
</html>"""


def _extract_client_ip(request: Request) -> str:
    for header in ("x-vercel-proxied-for", "x-real-ip", "x-forwarded-for"):
        raw = (request.headers.get(header) or "").split(",")[0].strip()
        if raw:
            return raw
    return request.client.host if request.client else "unknown"


@app.get("/verify-ip", response_class=HTMLResponse)
async def verify_ip_page(
    request: Request,
    token: str = Query(default=""),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> HTMLResponse:
    """Verify user's IP address and country via signed Telegram verification link."""
    parsed = verify_ip_verify_token(token, db, settings)
    if parsed is None:
        return HTMLResponse(
            _render_verify_html(
                "Invalid or Expired Link",
                "Please return to the Telegram bot and run /start for a new verification link.",
                ok=False,
            ),
            status_code=400,
        )

    uid, chat_id = parsed
    user_doc = db.get_user(uid)
    if not user_doc:
        return HTMLResponse(
            _render_verify_html("User Not Found", "Please run /start in the bot first.", ok=False),
            status_code=404,
        )

    config = db.get_bot_config()
    bot_username = str(config.get("bot_username") or "").strip().lstrip("@")
    bot_url = f"https://t.me/{bot_username}" if bot_username else ""

    if user_doc.get("is_banned") and not db.is_user_admin(uid):
        return HTMLResponse(
            _render_verify_html(
                "Account Blocked",
                "Your account is suspended and cannot access verification.",
                bot_url=bot_url,
                ok=False,
            ),
            status_code=403,
        )

    client_ip = _extract_client_ip(request)
    country = (request.headers.get("x-vercel-ip-country") or "").strip().upper()

    allowed_countries_raw = str(config.get("verify_ip_allowed_countries") or "").strip()
    if allowed_countries_raw:
        allowed_set = {
            c.strip().upper() for c in allowed_countries_raw.split(",") if c.strip()
        }
        if allowed_set and country not in allowed_set:
            return HTMLResponse(
                _render_verify_html(
                    "Region Not Eligible",
                    "Verification is restricted to specific regions.",
                    bot_url=bot_url,
                    ok=False,
                ),
                status_code=403,
            )

    if config.get("verify_ip_block_duplicates", True) and client_ip != "unknown":
        other = db.find_other_user_by_ip(client_ip, uid)
        if other:
            if not db.is_user_admin(uid):
                db.set_user_ban(uid, True)
                db.users.update_one(
                    {"telegram_id": uid},
                    {
                        "$set": {
                            "pending_referrer_id": None,
                            "pending_state": None,
                            "ban_reason": "Duplicate IP address detected",
                            "duplicate_ip": client_ip,
                        }
                    },
                )
                ctx_ban = BotContext(
                    chat_id=chat_id,
                    user_id=uid,
                    first_name=str(user_doc.get("first_name") or "User"),
                    last_name=user_doc.get("last_name"),
                    username=user_doc.get("username"),
                    message_id=None,
                    text="",
                    args="",
                    reply_to_message=None,
                    contact=None,
                    is_callback=False,
                    callback_query_id=None,
                    user_doc=user_doc,
                    db=db,
                    tg=tg,
                    settings=settings,
                    public_base_url=_extract_base_url(request),
                )
                await tg.send_message(
                    chat_id,
                    render_dynamic_text(
                        config, "txt_verify_ip_duplicate_blocked", ctx=ctx_ban
                    ),
                    parse_mode="HTML",
                )
                log_chat, log_thread = get_admin_log_target(
                    config, fallback_chat_id=settings.owner_id
                )
                if log_chat and str(log_chat) != str(uid):
                    other_id = other.get("telegram_id")
                    await tg.send_message(
                        log_chat,
                        (
                            "🛡️ <b>Duplicate IP Auto-Block</b>\n"
                            f"• Blocked User: <code>{uid}</code>\n"
                            f"• Existing User: <code>{other_id}</code>\n"
                            f"• IP: <code>{escape_html(client_ip)}</code>"
                        ),
                        parse_mode="HTML",
                        message_thread_id=log_thread,
                    )

            return HTMLResponse(
                _render_verify_html(
                    "Duplicate IP Detected — Account Blocked",
                    "Another account already verified from this IP address. Your account has been blocked.",
                    bot_url=bot_url,
                    ok=False,
                ),
                status_code=403,
            )

    already_ip_verified = bool(user_doc.get("ip_verified"))
    db.mark_ip_verified(uid, client_ip, country)
    if not already_ip_verified:
        ctx = BotContext(
            chat_id=chat_id,
            user_id=uid,
            first_name=str(user_doc.get("first_name") or "User"),
            last_name=user_doc.get("last_name"),
            username=user_doc.get("username"),
            message_id=None,
            text="",
            args="",
            reply_to_message=None,
            contact=None,
            is_callback=False,
            callback_query_id=None,
            user_doc=db.get_user(uid) or user_doc,
            db=db,
            tg=tg,
            settings=settings,
            public_base_url=_extract_base_url(request),
        )
        await complete_verification_flow(ctx)

    return HTMLResponse(
        _render_verify_html(
            "Connection Verified",
            "You can now return to Telegram to continue.",
            bot_url=bot_url,
            ok=True,
        )
    )
