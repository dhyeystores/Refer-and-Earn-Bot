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

from app.config import Settings, get_settings
from app.db import BotDatabase, get_mongo_database
from app.handlers.router import cleanup_due_deletes, process_update
from app.telegram import TelegramClient
from app.web_admin import get_db, get_tg_client, router as web_admin_router


class VercelRewritePathMiddleware:
    """Restore original request path when Vercel rewrites /(.*) to /api/index.py."""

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
    forwarded_host = request.headers.get("x-forwarded-host")
    forwarded_proto = request.headers.get("x-forwarded-proto", "https")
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
    return {"webhook_url": webhook_url, "telegram_response": result}


@app.get("/api/cron/cleanup")
async def cron_cleanup(
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, int]:
    """Delete any expired auto-delete messages stored in pending_deletes."""
    deleted = await cleanup_due_deletes(db, tg)
    return {"deleted": deleted}


@app.exception_handler(404)
async def debug_404_handler(request: Request, _exc: Any) -> Any:
    """Temporarily expose non-secret routing scope metadata to diagnose Vercel path."""
    from fastapi.responses import JSONResponse

    interesting_headers = {
        k: v
        for k, v in request.headers.items()
        if k.startswith("x-") and "secret" not in k and "token" not in k
    }
    return JSONResponse(
        status_code=404,
        content={
            "detail": "Not Found",
            "scope_path": request.scope.get("path"),
            "root_path": request.scope.get("root_path"),
            "url_path": request.url.path,
            "headers": interesting_headers,
        },
    )
