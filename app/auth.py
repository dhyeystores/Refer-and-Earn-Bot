"""Stateless HMAC-SHA256 session tokens, magic-link tokens, and password hashing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from app.config import Settings
from app.db import BotDatabase


def hash_password(password: str) -> str:
    """Hash a dashboard password using PBKDF2-HMAC-SHA256 with a random salt."""
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not stored_hash or "$" not in stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 200_000)
    return hmac.compare_digest(dk.hex(), expected_hex)


def _sign_payload(payload: dict[str, Any], secret_key: str) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        secret_key.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{b64_payload}.{sig}"


def _verify_signed_token(token: str, secret_key: str) -> dict[str, Any] | None:
    if not token or "." not in token or not secret_key:
        return None
    b64_payload, provided_sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        secret_key.encode("utf-8"), b64_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        return None

    padding = "=" * (-len(b64_payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(b64_payload + padding).decode("utf-8"))
    except Exception:
        return None

    exp = data.get("exp")
    if not isinstance(exp, (int, float)) or time.time() > exp:
        return None
    return data


def _get_signing_key(db: BotDatabase, settings: Settings) -> str:
    db_secret = db.ensure_session_secret()
    return f"{db_secret}:{settings.bot_token}"


def create_session_token(
    db: BotDatabase, settings: Settings, actor: str = "admin", ttl_seconds: int = 86400 * 7
) -> str:
    """Create a stateless 7-day admin session cookie token."""
    payload = {"typ": "session", "sub": actor, "exp": int(time.time()) + ttl_seconds}
    return _sign_payload(payload, _get_signing_key(db, settings))


def verify_session_token(
    token: str, db: BotDatabase, settings: Settings
) -> dict[str, Any] | None:
    """Verify a dashboard session token."""
    data = _verify_signed_token(token, _get_signing_key(db, settings))
    if not data or data.get("typ") != "session":
        return None
    return data


def create_magic_login_token(
    db: BotDatabase, settings: Settings, user_id: int, ttl_seconds: int = 900
) -> str:
    """Create a short-lived (15 min) magic-link token issued via Telegram /panel."""
    payload = {
        "typ": "magic",
        "uid": user_id,
        "exp": int(time.time()) + ttl_seconds,
    }
    return _sign_payload(payload, _get_signing_key(db, settings))


def verify_magic_login_token(
    token: str, db: BotDatabase, settings: Settings
) -> int | None:
    """Verify a magic-link token and return the Telegram user ID if still an admin."""
    data = _verify_signed_token(token, _get_signing_key(db, settings))
    if not data or data.get("typ") != "magic":
        return None
    uid = data.get("uid")
    if not isinstance(uid, int) or not db.is_user_admin(uid):
        return None
    return uid


def create_ip_verify_token(
    db: BotDatabase, settings: Settings, user_id: int, chat_id: int, ttl_seconds: int = 900
) -> str:
    """Create a short-lived signed token for web IP verification."""
    payload = {
        "typ": "ip_verify",
        "uid": user_id,
        "cid": chat_id,
        "exp": int(time.time()) + ttl_seconds,
    }
    return _sign_payload(payload, _get_signing_key(db, settings))


def verify_ip_verify_token(
    token: str, db: BotDatabase, settings: Settings
) -> tuple[int, int] | None:
    """Verify a web IP verification token and return (user_id, chat_id)."""
    data = _verify_signed_token(token, _get_signing_key(db, settings))
    if not data or data.get("typ") != "ip_verify":
        return None
    uid = data.get("uid")
    cid = data.get("cid")
    if not isinstance(uid, int) or not isinstance(cid, int):
        return None
    return uid, cid
