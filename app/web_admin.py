"""Web Admin Dashboard API routes and session authentication."""

from __future__ import annotations

import csv
import hmac
import io
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.auth import (
    create_session_token,
    hash_password,
    verify_magic_login_token,
    verify_password,
    verify_session_token,
)
from app.config import (
    DEFAULT_BOT_COMMANDS,
    DEFAULT_COMMAND_TEXTS,
    DEFAULT_FAQS,
    Settings,
    get_settings,
)
from app.db import BotDatabase, get_mongo_database, utc_now
from app.geoip import resolve_ip_region
from app.handlers.common import (
    ensure_commands_synced,
    escape_html,
    format_inr,
    format_num,
    get_admin_log_target,
    normalize_bot_commands,
    normalize_membership_channels,
    render_dynamic_text,
    resolve_log_target,
    run_referral_clawback_for_user,
    bulk_add_channels_and_groups,
    check_all_registered_channels,
)
from app.telegram import TelegramClient

router = APIRouter()

DASHBOARD_HTML_PATH = Path(__file__).resolve().parent / "web" / "dashboard.html"
SESSION_COOKIE_NAME = "admin_session"

EDITABLE_CONFIG_KEYS = {
    "bot_name",
    "bot_username",
    "coin_name",
    "currency_symbol",
    "coin_to_inr_rate",
    "wallet_type",
    "welcome_bonus_enabled",
    "welcome_bonus",
    "bonus",
    "bonus_cooldown_hours",
    "ref_bonus",
    "referral_require_referred_fsub",
    "referral_require_referrer_fsub",
    "referral_clawback_enabled",
    "streak_bonus_enabled",
    "streak_bonus_step",
    "streak_max_days",
    "leaderboard_enabled",
    "promo_codes_enabled",
    "tasks_enabled",
    "tasks",
    "min_withdraw",
    "max_withdraw",
    "wallet_block_duplicates",
    "wallet_lock_on_pending_withdraw",
    "allow_multiple_pending_withdrawals",
    "rate_limit_max_per_minute",
    "rate_limit_cooldown_seconds",
    "daily_bonus_enabled",
    "withdrawals_enabled",
    "video_rewards_enabled",
    "video_delete_seconds",
    "protect_video_content",
    "video_links",
    "membership_channels",
    "force_sub_enabled",
    "required_channel",
    "private_log_channel",
    "public_log_channel",
    "log_chat_id",
    "log_topic_id",
    "do_log_bonus",
    "welcome_message",
    "menu_message",
    "share_text",
    "powered_by_text",
    "powered_by_url",
    "maintenance_mode",
    "maintenance_message",
    "notify_owner_new_user",
    "notify_owner_withdrawal",
    "texts",
    "faqs",
    "bot_commands",
    "auto_sync_commands",
    "verify_captcha_enabled",
    "verify_phone_enabled",
    "verify_phone_block_duplicates",
    "verify_phone_allowed_prefixes",
    "verify_phone_blocked_prefixes",
    "verify_ip_enabled",
    "verify_ip_block_duplicates",
    "verify_ip_block_vpn",
    "verify_device_fingerprint_enabled",
    "verify_ip_allowed_countries",
    "verify_avatar_enabled",
    "verify_username_enabled",
    "verify_nickname_enabled",
    "verify_nickname_min_length",
}


def get_db(settings: Settings = Depends(get_settings)) -> BotDatabase:
    """Provide the MongoDB Atlas repository."""
    return BotDatabase(get_mongo_database(settings), settings)


def get_tg_client(settings: Settings = Depends(get_settings)) -> TelegramClient:
    """Provide the Telegram Bot API client."""
    return TelegramClient(settings.bot_token)


def _serialize_doc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _serialize_doc(v) for k, v in value.items() if k != "_id"}
    if isinstance(value, list):
        return [_serialize_doc(v) for v in value]
    return value


def _sanitize_config(config: dict[str, Any]) -> dict[str, Any]:
    cleaned = _serialize_doc(config)
    cleaned.pop("admin_panel_password_hash", None)
    cleaned.pop("session_secret", None)
    cleaned.pop("commands_sync_hash", None)
    return cleaned


def _get_base_url(request: Request) -> str:
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
    if forwarded_host:
        return f"{forwarded_proto}://{forwarded_host}".rstrip("/")
    return str(request.base_url).rstrip("/")


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    is_https = (
        request.headers.get("x-forwarded-proto", "").lower() == "https"
        or request.url.scheme == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        max_age=86400 * 7,
        path="/",
    )


def require_dashboard_session(
    admin_session: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """FastAPI dependency enforcing an authenticated Web Admin session cookie."""
    if not admin_session:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = verify_session_token(admin_session, db, settings)
    if not payload:
        raise HTTPException(status_code=401, detail="Session expired or invalid")
    return payload


class SetupPayload(BaseModel):
    owner_id: int
    bot_token: str
    password: str = Field(min_length=6)


class LoginPayload(BaseModel):
    password: str


class BalanceUpdatePayload(BaseModel):
    mode: str = Field(pattern="^(add|set)$")
    amount: float
    notify: bool = True


class BanUpdatePayload(BaseModel):
    is_banned: bool
    notify: bool = True


class AdminRolePayload(BaseModel):
    is_admin: bool
    notify: bool = True


class DirectMessagePayload(BaseModel):
    text: str = Field(min_length=1)


class BroadcastPayload(BaseModel):
    text: str = Field(min_length=1)


class PromoCreatePayload(BaseModel):
    code: str = Field(min_length=1)
    reward: float = Field(gt=0)
    expires_hours: float = Field(default=0.0, ge=0.0)
    allowed_user_id: int | None = Field(default=None, ge=1)


class BulkChannelsPayload(BaseModel):
    links: str = Field(min_length=1)


def _record_admin_ip(request: Request, db: BotDatabase, uid: int) -> None:
    """Record admin IP & GeoIP2 region when logging into the panel without blocking."""
    if not uid or not db.get_user(uid):
        return
    client_ip = ""
    for header in ("x-vercel-proxied-for", "x-real-ip", "x-forwarded-for"):
        raw = (request.headers.get(header) or "").split(",")[0].strip()
        if raw:
            client_ip = raw
            break
    if not client_ip and request.client:
        client_ip = request.client.host
    if not client_ip or client_ip in {"unknown", "testclient"}:
        return
    country = (request.headers.get("x-vercel-ip-country") or "").strip().upper()
    geo = resolve_ip_region(
        client_ip,
        header_country=country,
        header_region=request.headers.get("x-vercel-ip-country-region") or "",
        header_city=request.headers.get("x-vercel-ip-city") or "",
    )
    db.mark_ip_verified(
        uid,
        client_ip,
        geo.get("country_code") or country,
        region=geo.get("label") or "",
        city=geo.get("city") or "",
        country_name=geo.get("country_name") or "",
    )


@router.get("/admin", response_class=HTMLResponse)
async def admin_dashboard_page(
    request: Request,
    token: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
) -> Response:
    """Serve the Web Admin Dashboard UI (and exchange Telegram magic tokens)."""
    if token:
        uid = verify_magic_login_token(token, db, settings)
        if uid is not None:
            _record_admin_ip(request, db, uid)
            resp = RedirectResponse(url="/admin", status_code=302)
            session_tok = create_session_token(db, settings, actor=f"tg:{uid}")
            _set_session_cookie(resp, request, session_tok)
            return resp

    if not DASHBOARD_HTML_PATH.exists():
        raise HTTPException(status_code=500, detail="Dashboard UI file missing.")
    return HTMLResponse(DASHBOARD_HTML_PATH.read_text(encoding="utf-8"))


@router.get("/api/admin/auth/status")
async def auth_status(
    admin_session: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
) -> dict[str, bool]:
    """Report authentication state and whether initial password setup is complete."""
    config = db.get_bot_config()
    password_configured = bool(config.get("admin_panel_password_hash"))
    authenticated = bool(
        admin_session and verify_session_token(admin_session, db, settings)
    )
    return {
        "authenticated": authenticated,
        "password_configured": password_configured,
        "owner_id_configured": bool(settings.owner_id),
    }


@router.post("/api/admin/auth/setup")
async def auth_setup(
    payload: SetupPayload,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
) -> dict[str, bool]:
    """Initialize the Web Admin Panel password using OWNER_ID + BOT_TOKEN verification."""
    config = db.get_bot_config()
    if config.get("admin_panel_password_hash"):
        raise HTTPException(status_code=400, detail="Admin password is already configured.")

    if settings.owner_id and payload.owner_id != settings.owner_id:
        raise HTTPException(status_code=403, detail="Invalid Owner ID.")

    if not settings.bot_token or not hmac.compare_digest(
        payload.bot_token.strip(), settings.bot_token
    ):
        raise HTTPException(status_code=403, detail="Invalid Bot Token.")

    db.update_bot_config(
        {
            "admin_panel_password_hash": hash_password(payload.password),
            "public_base_url": _get_base_url(request),
        }
    )
    session_tok = create_session_token(db, settings, actor="owner")
    _set_session_cookie(response, request, session_tok)
    return {"ok": True}


@router.post("/api/admin/auth/login")
async def auth_login(
    payload: LoginPayload,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
) -> dict[str, bool]:
    """Authenticate an admin using the dashboard password stored in MongoDB."""
    config = db.get_bot_config()
    stored_hash = str(config.get("admin_panel_password_hash") or "")
    if not stored_hash:
        raise HTTPException(
            status_code=400, detail="Panel not initialized yet. Complete setup first."
        )
    if not verify_password(payload.password, stored_hash):
        raise HTTPException(status_code=401, detail="Invalid password.")

    if settings.owner_id:
        _record_admin_ip(request, db, settings.owner_id)
    session_tok = create_session_token(db, settings, actor="admin")
    _set_session_cookie(response, request, session_tok)
    return {"ok": True}


@router.post("/api/admin/auth/logout")
async def auth_logout(response: Response) -> dict[str, bool]:
    """Clear the admin session cookie."""
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/api/admin/overview")
async def admin_overview(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Return live stats, dynamic bot config, admin list, and webhook status."""
    config = _sanitize_config(db.get_bot_config())
    stats = db.get_dashboard_stats()
    admins = [_serialize_doc(a) for a in db.list_admins()]

    webhook_info: dict[str, Any] = {}
    try:
        wh = await tg.get_webhook_info()
        if wh.get("ok"):
            webhook_info = wh.get("result") or {}
        else:
            webhook_info = {"error": wh.get("description") or "Failed to get webhook info"}
    except Exception as exc:
        webhook_info = {"error": str(exc)}

    bot_info: dict[str, Any] = {}
    try:
        me = await tg.get_me()
        if me.get("ok"):
            bot_info = me.get("result") or {}
        else:
            bot_info = {"error": me.get("description") or "Invalid BOT_TOKEN"}
    except Exception as exc:
        bot_info = {"error": str(exc)}

    tok = settings.bot_token
    token_hint = (
        f"{tok[:10]}...{tok[-4:]}"
        if len(tok) > 15
        else ("set" if tok else "missing")
    )

    return {
        "stats": stats,
        "config": config,
        "default_texts": DEFAULT_COMMAND_TEXTS,
        "default_faqs": DEFAULT_FAQS,
        "default_commands": DEFAULT_BOT_COMMANDS,
        "owner_id": settings.owner_id,
        "admins": admins,
        "webhook": webhook_info,
        "bot": bot_info,
        "token_hint": token_hint,
    }


@router.put("/api/admin/settings")
async def admin_update_settings(
    payload: dict[str, Any],
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Update any dynamic bot settings in MongoDB Atlas."""
    updates: dict[str, Any] = {}
    for key, val in payload.items():
        if key not in EDITABLE_CONFIG_KEYS:
            continue
        if key == "video_links":
            if not isinstance(val, list):
                raise HTTPException(status_code=400, detail="video_links must be a list")
            cleaned_links = []
            for idx, item in enumerate(val):
                if not isinstance(item, dict) or not str(item.get("link", "")).strip():
                    raise HTTPException(
                        status_code=400, detail=f"Invalid video item at index {idx}"
                    )
                cleaned_links.append(
                    {
                        "title": str(item.get("title") or f"Reward Video {idx + 1}").strip(),
                        "link": str(item["link"]).strip(),
                        "required": max(1, int(item.get("required", 1))),
                    }
                )
            cleaned_links.sort(key=lambda x: x["required"])
            updates["video_links"] = cleaned_links
        elif key == "membership_channels":
            if not isinstance(val, (str, list)):
                raise HTTPException(
                    status_code=400, detail="membership_channels must be a list or string"
                )
            updates["membership_channels"] = normalize_membership_channels(val)
            updates["required_channel"] = ""
        elif key == "texts":
            if not isinstance(val, dict):
                raise HTTPException(status_code=400, detail="texts must be an object")
            updates["texts"] = {str(k): str(v) for k, v in val.items() if k in DEFAULT_COMMAND_TEXTS}
        elif key == "faqs":
            if not isinstance(val, list):
                raise HTTPException(status_code=400, detail="faqs must be a list")
            cleaned_faqs = []
            for item in val:
                if not isinstance(item, dict):
                    continue
                q = str(item.get("question") or "").strip()
                a = str(item.get("answer") or "").strip()
                if q and a:
                    cleaned_faqs.append({"question": q, "answer": a})
            updates["faqs"] = cleaned_faqs
        elif key == "bot_commands":
            try:
                updates["bot_commands"] = normalize_bot_commands(val)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            updates["commands_sync_hash"] = ""
        elif key == "tasks":
            if not isinstance(val, list):
                raise HTTPException(status_code=400, detail="tasks must be a list")
            cleaned_tasks = []
            for idx, item in enumerate(val):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                tid = str(item.get("id") or f"task_{uuid.uuid4().hex[:8]}").strip()
                cleaned_tasks.append(
                    {
                        "id": tid,
                        "title": title,
                        "description": str(item.get("description") or "").strip(),
                        "url": str(item.get("url") or "").strip(),
                        "check_chat_id": str(item.get("check_chat_id") or "").strip(),
                        "reward": max(0.0, float(item.get("reward", 0.0) or 0.0)),
                        "active": bool(item.get("active", True)),
                    }
                )
            updates["tasks"] = cleaned_tasks
        elif key in {
            "coin_to_inr_rate",
            "welcome_bonus",
            "bonus",
            "bonus_cooldown_hours",
            "streak_bonus_step",
            "ref_bonus",
            "min_withdraw",
            "max_withdraw",
            "rate_limit_cooldown_seconds",
        }:
            try:
                num = float(val)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"{key} must be numeric") from exc
            updates[key] = max(0.0, num)
        elif key in {
            "video_delete_seconds",
            "verify_nickname_min_length",
            "streak_max_days",
            "rate_limit_max_per_minute",
        }:
            try:
                num_i = int(val)
                if key in {"verify_nickname_min_length", "streak_max_days"}:
                    updates[key] = max(1, num_i)
                else:
                    updates[key] = max(0, num_i)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"{key} must be integer") from exc
        elif key in {
            "welcome_bonus_enabled",
            "daily_bonus_enabled",
            "streak_bonus_enabled",
            "leaderboard_enabled",
            "promo_codes_enabled",
            "tasks_enabled",
            "withdrawals_enabled",
            "wallet_block_duplicates",
            "wallet_lock_on_pending_withdraw",
            "allow_multiple_pending_withdrawals",
            "video_rewards_enabled",
            "protect_video_content",
            "do_log_bonus",
            "force_sub_enabled",
            "referral_require_referred_fsub",
            "referral_require_referrer_fsub",
            "referral_clawback_enabled",
            "auto_sync_commands",
            "verify_captcha_enabled",
            "verify_phone_enabled",
            "verify_phone_block_duplicates",
            "verify_ip_enabled",
            "verify_ip_block_duplicates",
            "verify_ip_block_vpn",
            "verify_device_fingerprint_enabled",
            "verify_avatar_enabled",
            "verify_username_enabled",
            "verify_nickname_enabled",
            "maintenance_mode",
            "notify_owner_new_user",
            "notify_owner_withdrawal",
        }:
            updates[key] = bool(val)
        elif key == "bot_username":
            updates[key] = str(val or "").strip().lstrip("@")
        else:
            updates[key] = str(val or "").strip()

    if not updates:
        raise HTTPException(status_code=400, detail="No valid settings fields provided.")

    updated = db.update_bot_config(updates)
    commands_sync = None
    if "bot_commands" in updates:
        commands_sync = await ensure_commands_synced(
            db, tg, settings, updated, force=True
        )
    return {
        "ok": True,
        "config": _sanitize_config(updated),
        "commands_sync": commands_sync,
    }


@router.get("/api/admin/users")
async def admin_list_users(
    search: str = Query(default=""),
    filter: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=200),
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """List and search registered users with geoip2-enriched region info."""
    users, total = db.list_users(search=search, filter_type=filter, limit=limit)
    region_counts: dict[str, int] = {}
    enriched: list[dict[str, Any]] = []
    for u in users:
        ip_addr = str(u.get("verified_ip") or "").strip()
        region_label = str(u.get("verified_region") or "").strip()
        if ip_addr and not region_label:
            geo = resolve_ip_region(
                ip_addr, header_country=str(u.get("verified_country") or "")
            )
            region_label = geo.get("label") or "Unknown"
            u["verified_region"] = region_label
            if geo.get("city") and not u.get("verified_city"):
                u["verified_city"] = geo["city"]
            if geo.get("country_code") and not u.get("verified_country"):
                u["verified_country"] = geo["country_code"]
            if region_label and region_label != "Unknown":
                db.users.update_one(
                    {"telegram_id": u["telegram_id"]},
                    {
                        "$set": {
                            "verified_region": region_label,
                            "verified_city": u.get("verified_city"),
                            "verified_country": u.get("verified_country"),
                        }
                    },
                )
        bucket = region_label or ("Unknown" if ip_addr else "Unverified / No IP")
        region_counts[bucket] = region_counts.get(bucket, 0) + 1
        enriched.append(_serialize_doc(u))

    region_summary = [
        {"region": reg, "count": cnt}
        for reg, cnt in sorted(region_counts.items(), key=lambda x: x[1], reverse=True)
    ]
    return {"users": enriched, "total": total, "region_summary": region_summary}


@router.post("/api/admin/users/{user_id}/balance")
async def admin_update_balance(
    user_id: int,
    payload: BalanceUpdatePayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Add to or set a user's coin balance."""
    if payload.mode == "set":
        new_bal = db.set_balance(user_id, payload.amount)
    else:
        new_bal = db.add_balance(user_id, payload.amount)

    if payload.notify:
        config = db.get_bot_config()
        coin_name = str(config.get("coin_name") or "YEY")
        if payload.mode == "add":
            msg = f"💸 Admin has updated your balance by {format_num(payload.amount)} {coin_name} (Balance: {format_num(new_bal)} {coin_name})."
        else:
            msg = f"💸 Admin has set your balance to {format_num(new_bal)} {coin_name}."
        await tg.send_message(user_id, msg)

    return {"ok": True, "balance": new_bal}


@router.post("/api/admin/users/{user_id}/ban")
async def admin_ban_user(
    user_id: int,
    payload: BanUpdatePayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, bool]:
    """Ban or unban a user from the dashboard."""
    if settings.owner_id and user_id == settings.owner_id and payload.is_banned:
        raise HTTPException(status_code=400, detail="Cannot ban the bot owner.")
    db.set_user_ban(user_id, payload.is_banned)
    if payload.notify:
        msg = (
            "🚫 You have been banned by the admin."
            if payload.is_banned
            else "✅ You have been unbanned by the admin."
        )
        await tg.send_message(user_id, msg)
    return {"ok": True}


@router.post("/api/admin/users/{user_id}/admin")
async def admin_toggle_admin(
    user_id: int,
    payload: AdminRolePayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, bool]:
    """Promote or demote a user as bot admin."""
    db.set_user_admin(user_id, payload.is_admin)
    if payload.notify:
        msg = (
            "🎉 You’ve been promoted to Admin!"
            if payload.is_admin
            else "🔻 You’ve been removed from Admin."
        )
        await tg.send_message(user_id, msg)
    return {"ok": True}


@router.post("/api/admin/users/{user_id}/message")
async def admin_dm_user(
    user_id: int,
    payload: DirectMessagePayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Send a direct message to a user from the dashboard."""
    res = await tg.send_message(
        user_id,
        (
            "<b>💬 Message From Admin</b>\n"
            "➖➖➖➖➖➖➖➖➖➖➖➖\n"
            f"{escape_html(payload.text)}"
        ),
        parse_mode="HTML",
    )
    return {"ok": bool(res.get("ok")), "telegram_response": res}


@router.post("/api/admin/users/{user_id}/reset-verify")
async def admin_reset_user_verification(
    user_id: int,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, bool]:
    """Reset profile, captcha, phone, and IP verification flags for a user."""
    db.users.update_one(
        {"telegram_id": user_id},
        {
            "$set": {
                "profile_verified": False,
                "has_avatar": None,
                "captcha_verified": False,
                "phone_verified": False,
                "phone_number": None,
                "ip_verified": False,
                "verified_ip": None,
                "verified_country": None,
                "verified_region": None,
                "verified_city": None,
                "verified_country_name": None,
                "device_hash": None,
                "updated_at": utc_now(),
            }
        },
    )
    return {"ok": True}


@router.get("/api/admin/withdrawals")
async def admin_list_withdrawals(
    status: str = Query(default="all"),
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """List withdrawal requests filtered by status."""
    items = db.list_withdrawals(status=status, limit=100)
    return {"withdrawals": [_serialize_doc(w) for w in items]}


@router.post("/api/admin/withdrawals/{wid}/approve")
async def admin_approve_withdrawal(
    wid: str,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Approve a pending withdrawal request from the Web Dashboard."""
    req = db.resolve_withdrawal(wid, "approved", settings.owner_id or 0)
    if req is None:
        raise HTTPException(status_code=404, detail="Pending withdrawal not found")

    config = db.get_bot_config()
    coin_name = escape_html(config.get("coin_name") or "PTS")
    currency = escape_html(config.get("currency_symbol") or "₹")
    rate = float(config.get("coin_to_inr_rate", 1.0))
    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])
    clawback_info = {"count": 0, "amount": 0.0}
    if config.get("referral_clawback_enabled", False):
        cb_cnt, cb_amt = await run_referral_clawback_for_user(
            db, tg, config, user_id
        )
        clawback_info = {"count": cb_cnt, "amount": cb_amt}
    db.release_locked_balance(user_id, amt, refund_to_balance=False)

    ts = utc_now().strftime("[%d %b, %Y %H:%M UTC]")
    db.add_user_history(
        user_id, f"➖ Withdraw: <u>{format_num(amt)} {coin_name}</u> {ts}"
    )

    user_msg = render_dynamic_text(
        config,
        "txt_withdraw_approved_user",
        amount=format_num(amt),
        fiat_value=inr_str,
        wallet=escape_html(req.get("wallet")),
    )
    await tg.send_message(user_id, user_msg, parse_mode="HTML")

    public_log = str(config.get("public_log_channel") or "").strip()
    if public_log:
        pub_chat, pub_thread = resolve_log_target(public_log)
        if pub_chat:
            await tg.send_message(
                pub_chat,
                (
                    "📤 <b>New Withdrawal Sent</b>\n\n"
                    f"👤 <b>User:</b> {escape_html(req.get('name'))}\n"
                    f"💰 <b>Amount:</b> {format_num(amt)} {coin_name} ({currency}{inr_str})\n\n"
                    "💳 <b>Wallet Address:</b> <u>Hidden</u>"
                ),
                parse_mode="HTML",
                message_thread_id=pub_thread,
            )
    if str(config.get("log_chat_id") or "").strip():
        log_chat, log_thread = get_admin_log_target(config)
        if log_chat:
            await tg.send_message(
                log_chat,
                (
                    "✅ <b>Withdrawal Approved (Web Panel)</b>\n"
                    f"• User ID: <code>{user_id}</code>\n"
                    f"• Amount: <b>{format_num(amt)} {coin_name}</b> ({currency}{inr_str})\n"
                    f"• Request ID: <code>{escape_html(wid)}</code>"
                ),
                parse_mode="HTML",
                message_thread_id=log_thread,
            )
    return {"ok": True, "withdrawal": _serialize_doc(req), "clawback": clawback_info}


@router.post("/api/admin/withdrawals/{wid}/decline")
async def admin_decline_withdrawal(
    wid: str,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Decline a pending withdrawal request and refund the user's locked points."""
    req = db.resolve_withdrawal(wid, "declined", settings.owner_id or 0)
    if req is None:
        raise HTTPException(status_code=404, detail="Pending withdrawal not found")

    config = db.get_bot_config()
    rate = float(config.get("coin_to_inr_rate", 1.0))
    amt = float(req.get("amount", 0.0))
    inr_str = format_inr(amt, rate)
    user_id = int(req["user_id"])
    db.release_locked_balance(user_id, amt, refund_to_balance=True)

    user_msg = render_dynamic_text(
        config,
        "txt_withdraw_rejected_user",
        amount=format_num(amt),
        fiat_value=inr_str,
        wallet=escape_html(req.get("wallet")),
    )
    await tg.send_message(user_id, user_msg, parse_mode="HTML")
    return {"ok": True, "withdrawal": _serialize_doc(req)}


@router.post("/api/admin/broadcast")
async def admin_broadcast(
    payload: BroadcastPayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, int]:
    """Broadcast a message to all registered users from the Web Dashboard."""
    user_ids = db.list_all_user_ids()
    sent = 0
    failed = 0
    for uid in user_ids:
        res = await tg.send_message(uid, payload.text)
        if res.get("ok"):
            sent += 1
        else:
            failed += 1
    return {"total": len(user_ids), "sent": sent, "failed": failed}


@router.post("/api/admin/webhook/sync")
async def admin_sync_webhook(
    request: Request,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Register this deployment's /api/webhook URL and commands with Telegram."""
    base_url = _get_base_url(request)
    db.update_bot_config({"public_base_url": base_url})
    webhook_url = f"{base_url}/api/webhook"
    res = await tg.set_webhook(
        webhook_url,
        secret_token=settings.webhook_secret or None,
    )
    cmd_sync = await ensure_commands_synced(db, tg, settings, force=True)
    return {
        "ok": bool(res.get("ok")),
        "webhook_url": webhook_url,
        "telegram_response": res,
        "commands_sync": cmd_sync,
    }


@router.post("/api/admin/commands/sync")
async def admin_sync_commands(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Push the configured bot commands menu to Telegram via setMyCommands."""
    res = await ensure_commands_synced(db, tg, settings, force=True)
    return {
        "ok": bool(res and res.get("ok")),
        "telegram_response": res or {"ok": False, "description": "BOT_TOKEN not configured."},
    }


@router.post("/api/admin/test-bot")
async def admin_test_bot(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    settings: Settings = Depends(get_settings),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Send a test message to OWNER_ID to verify BOT_TOKEN and Telegram connectivity."""
    if not settings.owner_id:
        return {"ok": False, "detail": "OWNER_ID is not set in Vercel environment variables."}
    res = await tg.send_message(
        settings.owner_id,
        "✅ Bot test from Web Admin Panel succeeded!",
    )
    return {"ok": bool(res.get("ok")), "telegram_response": res}


@router.post("/api/admin/users/{user_id}/audit-referrals")
async def admin_audit_user_referrals(
    user_id: int,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Audit a user's referrals and claw back points for banned or unjoined referrals."""
    config = db.get_bot_config()
    cb_cnt, cb_amt = await run_referral_clawback_for_user(db, tg, config, user_id)
    return {"ok": True, "clawback_count": cb_cnt, "clawback_amount": cb_amt}


@router.get("/api/admin/promo-codes")
async def admin_list_promo_codes(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """List all promo / gift codes."""
    codes = [_serialize_doc(c) for c in db.list_promo_codes()]
    return {"promo_codes": codes}


@router.post("/api/admin/promo-codes")
async def admin_create_promo_code(
    payload: PromoCreatePayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """Create one or more promo / gift codes (one per line), skipping duplicates."""
    result = db.create_promo_codes_bulk(
        payload.code,
        payload.reward,
        expires_hours=payload.expires_hours,
        allowed_user_id=payload.allowed_user_id,
    )
    created = [_serialize_doc(c) for c in result["created"]]
    duplicates = result["duplicates"]
    invalid = result["invalid"]

    if not created:
        parts = []
        if duplicates:
            parts.append(f"Duplicate code(s): {', '.join(duplicates)}")
        if invalid:
            parts.append(f"Invalid code(s): {', '.join(invalid)}")
        detail = " | ".join(parts) if parts else "No valid promo codes provided."
        raise HTTPException(status_code=400, detail=detail)

    return {
        "ok": True,
        "created": created,
        "created_count": len(created),
        "duplicates": duplicates,
        "invalid": invalid,
        "promo_code": created[0] if len(created) == 1 else None,
    }


@router.post("/api/admin/promo-codes/{code}/toggle")
async def admin_toggle_promo_code(
    code: str,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, Any]:
    """Enable or disable an existing promo code."""
    doc = db.toggle_promo_code(code)
    if doc is None:
        raise HTTPException(status_code=404, detail="Promo code not found")
    return {"ok": True, "promo_code": _serialize_doc(doc)}


@router.delete("/api/admin/promo-codes/{code}")
async def admin_delete_promo_code(
    code: str,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> dict[str, bool]:
    """Delete a promo code and its claim history."""
    db.delete_promo_code(code)
    return {"ok": True}


@router.get("/api/admin/export/users.csv")
async def admin_export_users_csv(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> Response:
    """Export all users as a downloadable CSV report."""
    users, _ = db.list_users(limit=10000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "telegram_id",
            "first_name",
            "last_name",
            "username",
            "wallet",
            "balance",
            "locked_balance",
            "referral_count",
            "referral_earned",
            "bonus_streak",
            "phone_number",
            "verified_ip",
            "verified_country",
            "verified_region",
            "verified_city",
            "is_banned",
            "created_at",
        ]
    )
    for u in users:
        writer.writerow(
            [
                u.get("telegram_id", ""),
                u.get("first_name", ""),
                u.get("last_name", ""),
                u.get("username", ""),
                u.get("wallet", ""),
                u.get("balance", 0.0),
                u.get("locked_balance", 0.0),
                u.get("referral_count", 0),
                u.get("referral_earned", 0.0),
                u.get("bonus_streak", 0),
                u.get("phone_number", ""),
                u.get("verified_ip", ""),
                u.get("verified_country", ""),
                u.get("verified_region", ""),
                u.get("verified_city", ""),
                bool(u.get("is_banned", False)),
                u.get("created_at", ""),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="users_export.csv"'},
    )


@router.get("/api/admin/export/withdrawals.csv")
async def admin_export_withdrawals_csv(
    status: str = Query(default="all"),
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
) -> Response:
    """Export withdrawal requests as a downloadable CSV report."""
    rows = db.list_withdrawals(status=status, limit=10000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "wid",
            "user_id",
            "name",
            "username",
            "wallet",
            "amount",
            "status",
            "created_at",
            "processed_at",
        ]
    )
    for w in rows:
        writer.writerow(
            [
                w.get("wid", ""),
                w.get("user_id", ""),
                w.get("name", ""),
                w.get("username", ""),
                w.get("wallet", ""),
                w.get("amount", 0.0),
                w.get("status", ""),
                w.get("created_at", ""),
                w.get("processed_at", ""),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="withdrawals_export.csv"'},
    )


@router.post("/api/admin/channels/bulk-add")
async def admin_bulk_add_channels(
    payload: BulkChannelsPayload,
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Bulk-add channel/group links and verify bot admin permissions for each."""
    res = await bulk_add_channels_and_groups(db, tg, payload.links)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Bulk add failed"))
    return res


@router.post("/api/admin/channels/check-all")
async def admin_check_all_channels(
    _session: dict[str, Any] = Depends(require_dashboard_session),
    db: BotDatabase = Depends(get_db),
    tg: TelegramClient = Depends(get_tg_client),
) -> dict[str, Any]:
    """Verify bot membership and admin permissions across all registered channels/groups."""
    res = await check_all_registered_channels(db, tg)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error", "Check failed"))
    return res
