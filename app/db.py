"""MongoDB Atlas data access layer for the monetary Refer and Earn bot."""

from __future__ import annotations

import copy
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.config import DEFAULT_BOT_CONFIG, DEFAULT_COMMAND_TEXTS, Settings

_client_cache: dict[str, MongoClient] = {}
_indexes_ready: set[str] = set()


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def get_mongo_database(settings: Settings) -> Database:
    """Return a cached PyMongo Database instance for MongoDB Atlas."""
    if not settings.mongodb_uri:
        raise RuntimeError("MONGODB_URI environment variable is not configured.")

    client = _client_cache.get(settings.mongodb_uri)
    if client is None:
        client = MongoClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=5000,
            socketTimeoutMS=10000,
            retryWrites=True,
        )
        _client_cache[settings.mongodb_uri] = client

    db = client[settings.mongodb_db_name]
    cache_key = f"{settings.mongodb_uri}:{settings.mongodb_db_name}"
    if cache_key not in _indexes_ready:
        repo = BotDatabase(db, settings)
        repo.ensure_indexes()
        _indexes_ready.add(cache_key)
    return db


class BotDatabase:
    """Repository wrapping all MongoDB Atlas collections and atomic operations."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.users = db["users"]
        self.referrals = db["referrals"]
        self.withdrawals = db["withdrawals"]
        self.bot_settings = db["settings"]
        self.pending_deletes = db["pending_deletes"]
        self.promo_codes = db["promo_codes"]
        self.promo_claims = db["promo_claims"]
        self.task_claims = db["task_claims"]
        self.rate_limits = db["rate_limits"]

    def ensure_indexes(self) -> None:
        """Create required MongoDB indexes idempotently."""
        self.users.create_index([("telegram_id", ASCENDING)], unique=True)
        self.referrals.create_index([("referred_id", ASCENDING)], unique=True)
        self.referrals.create_index([("referrer_id", ASCENDING)])
        self.withdrawals.create_index([("wid", ASCENDING)], unique=True)
        self.withdrawals.create_index(
            [("status", ASCENDING), ("user_id", ASCENDING)]
        )
        self.pending_deletes.create_index([("delete_at", ASCENDING)])
        self.promo_codes.create_index([("code", ASCENDING)], unique=True)
        self.promo_claims.create_index(
            [("code", ASCENDING), ("user_id", ASCENDING)], unique=True
        )
        self.task_claims.create_index(
            [("task_id", ASCENDING), ("user_id", ASCENDING)], unique=True
        )
        self.rate_limits.create_index([("user_id", ASCENDING)], unique=True)

    def ping(self) -> bool:
        """Check MongoDB Atlas connectivity."""
        result = self.db.command("ping")
        return bool(result.get("ok"))

    def _merge_config_defaults(self, doc: dict[str, Any]) -> dict[str, Any]:
        merged = copy.deepcopy(DEFAULT_BOT_CONFIG)
        saved_texts = doc.get("texts") if isinstance(doc.get("texts"), dict) else {}
        merged.update(doc)
        texts = dict(DEFAULT_COMMAND_TEXTS)
        texts.update({str(k): str(v) for k, v in saved_texts.items() if v is not None})
        merged["texts"] = texts

        # Backwards compatibility: include legacy required_channel in membership_channels
        raw_channels = list(merged.get("membership_channels") or [])
        normalized_channels: list[Any] = []
        seen_ids: set[str] = set()
        for ch in raw_channels:
            if isinstance(ch, dict):
                cid = str(ch.get("chat_id") or "").strip()
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    normalized_channels.append(ch)
            else:
                cid = str(ch).strip()
                if cid and cid not in seen_ids:
                    seen_ids.add(cid)
                    normalized_channels.append(cid)

        legacy_ch = str(merged.get("required_channel") or "").strip()
        if legacy_ch and legacy_ch not in seen_ids:
            normalized_channels.append(legacy_ch)
        merged["membership_channels"] = normalized_channels
        return merged

    def get_bot_config(self) -> dict[str, Any]:
        """Fetch or seed the singleton dynamic bot configuration document."""
        now = utc_now()
        seed = copy.deepcopy(DEFAULT_BOT_CONFIG)
        seed["_id"] = "bot_config"
        seed["session_secret"] = secrets.token_hex(32)
        seed["created_at"] = now
        seed["updated_at"] = now

        doc = self.bot_settings.find_one_and_update(
            {"_id": "bot_config"},
            {"$setOnInsert": seed},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return self._merge_config_defaults(doc)

    def ensure_session_secret(self) -> str:
        """Return a persistent session signing secret from MongoDB."""
        config = self.get_bot_config()
        secret = str(config.get("session_secret") or "")
        if not secret:
            secret = secrets.token_hex(32)
            self.update_bot_config({"session_secret": secret})
        return secret

    def update_bot_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Update fields in the singleton bot configuration document."""
        current = self.get_bot_config()
        final_updates = dict(updates)
        if "texts" in final_updates and isinstance(final_updates["texts"], dict):
            merged_texts = dict(current.get("texts") or DEFAULT_COMMAND_TEXTS)
            merged_texts.update(final_updates["texts"])
            final_updates["texts"] = merged_texts

        final_updates["updated_at"] = utc_now()
        doc = self.bot_settings.find_one_and_update(
            {"_id": "bot_config"},
            {"$set": final_updates},
            return_document=ReturnDocument.AFTER,
        )
        return self._merge_config_defaults(doc)

    def increment_stats(
        self, requests_inc: int = 1, message_length_inc: int = 0
    ) -> None:
        """Atomically increment global request and message length counters."""
        self.get_bot_config()
        self.bot_settings.update_one(
            {"_id": "bot_config"},
            {
                "$inc": {
                    "total_requests": requests_inc,
                    "total_message_length": message_length_inc,
                },
                "$set": {"updated_at": utc_now()},
            },
        )

    def upsert_user(
        self,
        telegram_id: int,
        first_name: str,
        username: str | None,
        last_name: str | None = None,
        increment_request: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Create or update a user record; returns (user_doc, is_new)."""
        now = utc_now()
        update_ops: dict[str, Any] = {
            "$set": {
                "first_name": first_name,
                "last_name": last_name,
                "username": username,
                "updated_at": now,
            },
            "$setOnInsert": {
                "telegram_id": telegram_id,
                "balance": 0.0,
                "locked_balance": 0.0,
                "wallet": None,
                "wallet_normalized": None,
                "is_banned": False,
                "is_admin": False,
                "referral_count": 0,
                "referral_earned": 0.0,
                "referred_by": None,
                "pending_referrer_id": None,
                "is_referred": False,
                "history": [],
                "welcome_bonus_claimed": False,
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
                "bonus_streak": 0,
                "unlocked_video_index": 0,
                "video_unlocked": False,
                "bonus_last_time": None,
                "pending_state": None,
                "created_at": now,
            },
        }
        if increment_request:
            update_ops["$inc"] = {"request_count": 1}
        else:
            update_ops["$setOnInsert"]["request_count"] = 0

        old_doc = self.users.find_one_and_update(
            {"telegram_id": telegram_id},
            update_ops,
            upsert=True,
            return_document=ReturnDocument.BEFORE,
        )
        user_doc = self.users.find_one({"telegram_id": telegram_id})
        is_new = old_doc is None
        return user_doc, is_new

    def get_user(self, telegram_id: int) -> dict[str, Any] | None:
        """Retrieve a user by Telegram ID."""
        return self.users.find_one({"telegram_id": telegram_id})

    def list_users(
        self,
        search: str = "",
        filter_type: str = "all",
        limit: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        """Search and filter users for the Admin Dashboard."""
        query: dict[str, Any] = {}
        if filter_type == "banned":
            query["is_banned"] = True
        elif filter_type == "admins":
            query["is_admin"] = True
        elif filter_type == "with_wallet":
            query["wallet"] = {"$ne": None}

        all_matching = list(self.users.find(query).sort("created_at", DESCENDING))
        term = search.strip().lower().lstrip("@")
        if term:
            filtered = []
            for u in all_matching:
                uid_str = str(u.get("telegram_id", ""))
                fname = str(u.get("first_name", "")).lower()
                lname = str(u.get("last_name") or "").lower()
                uname = str(u.get("username") or "").lower()
                wallet = str(u.get("wallet") or "").lower()
                vip = str(u.get("verified_ip") or "").lower()
                vreg = str(u.get("verified_region") or "").lower()
                vcountry = str(u.get("verified_country") or "").lower()
                vcity = str(u.get("verified_city") or "").lower()
                if (
                    term in uid_str
                    or term in fname
                    or term in lname
                    or term in uname
                    or term in wallet
                    or term in vip
                    or term in vreg
                    or term in vcountry
                    or term in vcity
                ):
                    filtered.append(u)
            all_matching = filtered

        total = len(all_matching)
        return all_matching[:limit], total

    def list_admins(self) -> list[dict[str, Any]]:
        """Return all users marked as admin."""
        return list(self.users.find({"is_admin": True}))

    def set_user_state(
        self, telegram_id: int, state: dict[str, Any] | None
    ) -> None:
        """Persist or clear multi-step conversation state for a user."""
        self.users.update_one(
            {"telegram_id": telegram_id},
            {"$set": {"pending_state": state, "updated_at": utc_now()}},
        )

    def set_user_wallet(self, telegram_id: int, wallet: str) -> None:
        """Save the user's payout wallet address and normalized lookup key."""
        cleaned = wallet.strip()
        self.users.update_one(
            {"telegram_id": telegram_id},
            {
                "$set": {
                    "wallet": cleaned,
                    "wallet_normalized": cleaned.lower(),
                    "updated_at": utc_now(),
                }
            },
        )

    def find_other_user_by_wallet(
        self, wallet: str, exclude_user_id: int
    ) -> dict[str, Any] | None:
        """Check if another user already uses the same normalized wallet address."""
        norm = wallet.strip().lower()
        if not norm:
            return None
        return self.users.find_one(
            {
                "telegram_id": {"$ne": exclude_user_id},
                "$or": [
                    {"wallet_normalized": norm},
                    {"wallet": wallet.strip()},
                ],
            }
        )

    def has_pending_withdrawal(self, user_id: int) -> bool:
        """Return True if the user currently has any pending withdrawal."""
        return (
            self.withdrawals.find_one({"user_id": int(user_id), "status": "pending"})
            is not None
        )

    def mark_captcha_verified(self, telegram_id: int) -> None:
        """Mark a user as having passed Captcha verification."""
        self.users.update_one(
            {"telegram_id": telegram_id},
            {"$set": {"captcha_verified": True, "updated_at": utc_now()}},
        )

    def update_profile_verification(
        self,
        telegram_id: int,
        *,
        profile_verified: bool,
        has_avatar: bool | None = None,
    ) -> None:
        """Store latest account profile check status (avatar/username/nickname)."""
        fields: dict[str, Any] = {
            "profile_verified": bool(profile_verified),
            "updated_at": utc_now(),
        }
        if has_avatar is not None:
            fields["has_avatar"] = bool(has_avatar)
        self.users.update_one({"telegram_id": telegram_id}, {"$set": fields})

    def mark_phone_verified(self, telegram_id: int, phone_number: str) -> None:
        """Mark a user as phone-verified and store their normalized phone number."""
        self.users.update_one(
            {"telegram_id": telegram_id},
            {
                "$set": {
                    "phone_verified": True,
                    "phone_number": phone_number,
                    "updated_at": utc_now(),
                }
            },
        )

    def find_other_user_by_phone(
        self, phone_number: str, exclude_user_id: int
    ) -> dict[str, Any] | None:
        """Check if another user already verified with the same phone number."""
        return self.users.find_one(
            {"phone_number": phone_number, "telegram_id": {"$ne": exclude_user_id}}
        )

    def mark_ip_verified(
        self,
        telegram_id: int,
        ip_address: str,
        country: str = "",
        device_hash: str = "",
        region: str = "",
        city: str = "",
        country_name: str = "",
    ) -> None:
        """Mark a user as IP/device-verified and store IP, country, region, city, and device."""
        fields: dict[str, Any] = {
            "ip_verified": True,
            "verified_ip": ip_address,
            "verified_country": country or None,
            "verified_region": region or None,
            "verified_city": city or None,
            "verified_country_name": country_name or None,
            "updated_at": utc_now(),
        }
        if device_hash:
            fields["device_hash"] = device_hash
        self.users.update_one(
            {"telegram_id": telegram_id},
            {"$set": fields},
        )

    def find_other_user_by_device(
        self, device_hash: str, exclude_user_id: int
    ) -> dict[str, Any] | None:
        """Check if another user already verified from the same browser fingerprint."""
        if not device_hash:
            return None
        return self.users.find_one(
            {"device_hash": device_hash, "telegram_id": {"$ne": exclude_user_id}}
        )

    def find_other_user_by_ip(
        self, ip_address: str, exclude_user_id: int
    ) -> dict[str, Any] | None:
        """Check if another user already verified from the same IP address."""
        return self.users.find_one(
            {"verified_ip": ip_address, "telegram_id": {"$ne": exclude_user_id}}
        )

    def add_user_history(self, telegram_id: int, entry: str, max_items: int = 10) -> None:
        """Prepend a transaction history line and keep the latest max_items entries."""
        user = self.get_user(telegram_id)
        if not user:
            return
        history = list(user.get("history") or [])
        history.insert(0, entry)
        self.users.update_one(
            {"telegram_id": telegram_id},
            {"$set": {"history": history[:max_items], "updated_at": utc_now()}},
        )

    def set_user_ban(self, telegram_id: int, is_banned: bool) -> None:
        """Ban or unban a user (upserts minimal doc if user hasn't started yet)."""
        now = utc_now()
        self.users.update_one(
            {"telegram_id": telegram_id},
            {
                "$set": {"is_banned": is_banned, "updated_at": now},
                "$setOnInsert": {
                    "telegram_id": telegram_id,
                    "first_name": "Unknown",
                    "last_name": None,
                    "username": None,
                    "balance": 0.0,
                    "locked_balance": 0.0,
                    "wallet": None,
                    "is_admin": False,
                    "referral_count": 0,
                    "referral_earned": 0.0,
                    "referred_by": None,
                    "pending_referrer_id": None,
                    "is_referred": False,
                    "history": [],
                    "unlocked_video_index": 0,
                    "video_unlocked": False,
                    "bonus_last_time": None,
                    "request_count": 0,
                    "pending_state": None,
                    "created_at": now,
                },
            },
            upsert=True,
        )

    def set_user_admin(self, telegram_id: int, is_admin: bool) -> None:
        """Promote or demote a user as admin."""
        now = utc_now()
        self.users.update_one(
            {"telegram_id": telegram_id},
            {
                "$set": {"is_admin": is_admin, "updated_at": now},
                "$setOnInsert": {
                    "telegram_id": telegram_id,
                    "first_name": "Admin",
                    "last_name": None,
                    "username": None,
                    "balance": 0.0,
                    "locked_balance": 0.0,
                    "wallet": None,
                    "is_banned": False,
                    "referral_count": 0,
                    "referral_earned": 0.0,
                    "referred_by": None,
                    "pending_referrer_id": None,
                    "is_referred": False,
                    "history": [],
                    "unlocked_video_index": 0,
                    "video_unlocked": False,
                    "bonus_last_time": None,
                    "request_count": 0,
                    "pending_state": None,
                    "created_at": now,
                },
            },
            upsert=True,
        )

    def is_user_admin(self, telegram_id: int) -> bool:
        """Return True if the user is the owner or an authorized admin."""
        if self.settings.owner_id and telegram_id == self.settings.owner_id:
            return True
        user = self.get_user(telegram_id)
        return bool(user and user.get("is_admin"))

    def add_balance(self, telegram_id: int, amount: float) -> float:
        """Atomically add (or subtract) points for a user and return new balance."""
        now = utc_now()
        doc = self.users.find_one_and_update(
            {"telegram_id": telegram_id},
            {
                "$inc": {"balance": amount},
                "$set": {"updated_at": now},
                "$setOnInsert": {
                    "telegram_id": telegram_id,
                    "first_name": "Unknown",
                    "last_name": None,
                    "username": None,
                    "locked_balance": 0.0,
                    "wallet": None,
                    "is_banned": False,
                    "is_admin": False,
                    "referral_count": 0,
                    "referral_earned": 0.0,
                    "referred_by": None,
                    "pending_referrer_id": None,
                    "is_referred": False,
                    "history": [],
                    "unlocked_video_index": 0,
                    "video_unlocked": False,
                    "bonus_last_time": None,
                    "request_count": 0,
                    "pending_state": None,
                    "created_at": now,
                },
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return float(doc.get("balance", 0.0))

    def set_balance(self, telegram_id: int, amount: float) -> float:
        """Set a user's point balance explicitly."""
        now = utc_now()
        doc = self.users.find_one_and_update(
            {"telegram_id": telegram_id},
            {"$set": {"balance": float(amount), "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return float(doc.get("balance", 0.0)) if doc else 0.0

    def lock_balance_if_sufficient(
        self, telegram_id: int, amount: float
    ) -> dict[str, Any] | None:
        """Atomically move amount from balance to locked_balance if sufficient."""
        return self.users.find_one_and_update(
            {"telegram_id": telegram_id, "balance": {"$gte": amount}},
            {
                "$inc": {"balance": -amount, "locked_balance": amount},
                "$set": {"updated_at": utc_now()},
            },
            return_document=ReturnDocument.AFTER,
        )

    def release_locked_balance(
        self, telegram_id: int, amount: float, refund_to_balance: bool
    ) -> None:
        """Release locked_balance on approval (deduct) or rejection (refund)."""
        inc_ops: dict[str, float] = {"locked_balance": -amount}
        if refund_to_balance:
            inc_ops["balance"] = amount
        user = self.get_user(telegram_id)
        current_locked = float(user.get("locked_balance", 0.0)) if user else 0.0
        if current_locked < amount:
            inc_ops["locked_balance"] = -current_locked
        self.users.update_one(
            {"telegram_id": telegram_id},
            {"$inc": inc_ops, "$set": {"updated_at": utc_now()}},
        )

    def set_pending_referrer(self, referred_id: int, referrer_id: int) -> str:
        """Record a pending referrer before channel join verification; returns status."""
        if referred_id == referrer_id:
            return "self"
        user = self.get_user(referred_id)
        if user and (user.get("is_referred") or user.get("referred_by") or user.get("pending_referrer_id")):
            return "already"
        if not self.get_user(referrer_id):
            return "missing"
        self.users.update_one(
            {"telegram_id": referred_id},
            {"$set": {"pending_referrer_id": referrer_id, "updated_at": utc_now()}},
        )
        return "ok"

    def finalize_referral(
        self, referred_id: int, bonus: float
    ) -> tuple[bool, int | None, int]:
        """Credit pending referrer once the user has joined all mandatory channels."""
        user = self.get_user(referred_id)
        if not user or user.get("is_referred"):
            return False, None, 0
        referrer_id = user.get("pending_referrer_id")
        if not referrer_id or int(referrer_id) == referred_id:
            self.users.update_one(
                {"telegram_id": referred_id},
                {"$set": {"is_referred": True, "pending_referrer_id": None}},
            )
            return False, None, 0

        ref_id_int = int(referrer_id)
        if not self.get_user(ref_id_int):
            return False, None, 0

        now = utc_now()
        try:
            self.referrals.insert_one(
                {
                    "referrer_id": ref_id_int,
                    "referred_id": referred_id,
                    "bonus_awarded": bonus,
                    "created_at": now,
                }
            )
        except DuplicateKeyError:
            self.users.update_one(
                {"telegram_id": referred_id},
                {"$set": {"is_referred": True, "pending_referrer_id": None}},
            )
            return False, None, 0

        self.users.update_one(
            {"telegram_id": referred_id},
            {
                "$set": {
                    "referred_by": ref_id_int,
                    "is_referred": True,
                    "pending_referrer_id": None,
                    "updated_at": now,
                }
            },
        )
        updated_referrer = self.users.find_one_and_update(
            {"telegram_id": ref_id_int},
            {
                "$inc": {
                    "referral_count": 1,
                    "balance": bonus,
                    "referral_earned": bonus,
                },
                "$set": {"updated_at": now},
            },
            return_document=ReturnDocument.AFTER,
        )
        self.bot_settings.update_one(
            {"_id": "bot_config"},
            {"$inc": {"total_referrals_global": 1}, "$set": {"updated_at": now}},
        )
        new_count = int(updated_referrer.get("referral_count", 1))
        return True, ref_id_int, new_count

    def record_referral(
        self, referrer_id: int, referred_id: int, bonus: float
    ) -> tuple[bool, int]:
        """Direct helper to record and immediately finalize a unique referral."""
        status = self.set_pending_referrer(referred_id, referrer_id)
        if status != "ok":
            return False, 0
        awarded, _, new_count = self.finalize_referral(referred_id, bonus)
        return awarded, new_count

    def get_recent_referrals(self, referrer_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """Fetch recent referred user profiles for a referrer."""
        refs = list(
            self.referrals.find({"referrer_id": referrer_id}).sort("created_at", DESCENDING)
        )[:limit]
        users: list[dict[str, Any]] = []
        for r in refs:
            u = self.get_user(int(r["referred_id"]))
            if u:
                users.append(u)
        return users

    def claim_daily_bonus(
        self,
        telegram_id: int,
        bonus_amount: float,
        cooldown_hours: float = 24.0,
        now: datetime | None = None,
    ) -> tuple[bool, float, int]:
        """Attempt an atomic bonus claim using configurable cooldown hours."""
        ok, new_bal, rem, _streak, _awarded = self.claim_daily_bonus_with_streak(
            telegram_id,
            bonus_amount,
            cooldown_hours=cooldown_hours,
            streak_enabled=False,
            now=now,
        )
        return ok, new_bal, rem

    def claim_daily_bonus_with_streak(
        self,
        telegram_id: int,
        base_bonus: float,
        *,
        cooldown_hours: float = 24.0,
        streak_enabled: bool = True,
        streak_step: float = 2.0,
        streak_max_days: int = 7,
        now: datetime | None = None,
    ) -> tuple[bool, float, int, int, float]:
        """Attempt an atomic bonus claim with optional consecutive daily streak reward."""
        current_time = now or utc_now()
        cooldown = max(0.0, float(cooldown_hours))
        cutoff = current_time - timedelta(hours=cooldown)

        user_before = self.get_user(telegram_id) or {}
        prev_last = user_before.get("bonus_last_time")
        prev_streak = int(user_before.get("bonus_streak", 0) or 0)

        new_streak = 1
        if streak_enabled and isinstance(prev_last, datetime):
            if prev_last.tzinfo is None:
                prev_last = prev_last.replace(tzinfo=timezone.utc)
            grace_hours = max(48.0, cooldown * 2.0)
            if prev_last >= current_time - timedelta(hours=grace_hours):
                new_streak = min(max(1, int(streak_max_days)), max(1, prev_streak) + 1)

        extra = max(0.0, float(streak_step)) * (new_streak - 1) if streak_enabled else 0.0
        total_award = round(float(base_bonus) + extra, 4)

        updated = self.users.find_one_and_update(
            {
                "telegram_id": telegram_id,
                "$or": [
                    {"bonus_last_time": None},
                    {"bonus_last_time": {"$exists": False}},
                    {"bonus_last_time": {"$lte": cutoff}},
                ],
            },
            {
                "$set": {
                    "bonus_last_time": current_time,
                    "bonus_streak": new_streak if streak_enabled else 0,
                    "updated_at": current_time,
                },
                "$inc": {"balance": total_award},
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated is not None:
            return (
                True,
                float(updated.get("balance", 0.0)),
                0,
                int(updated.get("bonus_streak", new_streak)),
                total_award,
            )

        user = self.get_user(telegram_id)
        last_time = user.get("bonus_last_time") if user else None
        if isinstance(last_time, datetime):
            if last_time.tzinfo is None:
                last_time = last_time.replace(tzinfo=timezone.utc)
            remaining = int(
                max(0, (last_time + timedelta(hours=cooldown) - current_time).total_seconds())
            )
        else:
            remaining = 0
        return (
            False,
            float(user.get("balance", 0.0)) if user else 0.0,
            remaining,
            int(user.get("bonus_streak", 0)) if user else 0,
            0.0,
        )

    def claim_welcome_bonus(
        self, telegram_id: int, bonus_amount: float
    ) -> tuple[bool, float]:
        """Atomically award one-time welcome bonus on first /start."""
        if bonus_amount <= 0:
            return False, 0.0
        now = utc_now()
        updated = self.users.find_one_and_update(
            {"telegram_id": telegram_id, "welcome_bonus_claimed": {"$ne": True}},
            {
                "$set": {"welcome_bonus_claimed": True, "updated_at": now},
                "$inc": {"balance": float(bonus_amount)},
            },
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            return False, 0.0
        return True, float(updated.get("balance", 0.0))

    def increment_unlocked_video(self, telegram_id: int, new_index: int) -> None:
        """Persist the user's unlocked video progress."""
        self.users.update_one(
            {"telegram_id": telegram_id},
            {
                "$set": {
                    "unlocked_video_index": new_index,
                    "video_unlocked": True,
                    "updated_at": utc_now(),
                }
            },
        )

    def create_withdrawal(
        self,
        user_id: int,
        name: str,
        username: str | None,
        wallet: str,
        amount: float,
        status: str = "pending",
    ) -> dict[str, Any]:
        """Insert a withdrawal request (confirming or pending)."""
        now = utc_now()
        wid = f"WD{int(time.time() * 1000)}"
        doc = {
            "wid": wid,
            "user_id": user_id,
            "name": name,
            "username": username or "N/A",
            "wallet": wallet,
            "amount": float(amount),
            "status": status,
            "created_at": now,
            "processed_at": None,
            "processed_by": None,
        }
        self.withdrawals.insert_one(doc)
        return doc

    def transition_withdrawal_status(
        self, wid: str, from_status: str, to_status: str
    ) -> dict[str, Any] | None:
        """Atomically move a withdrawal from from_status to to_status."""
        return self.withdrawals.find_one_and_update(
            {"wid": wid.strip(), "status": from_status},
            {"$set": {"status": to_status, "updated_at": utc_now()}},
            return_document=ReturnDocument.AFTER,
        )

    def list_pending_withdrawals(self) -> list[dict[str, Any]]:
        """Return all pending withdrawal requests sorted oldest first."""
        return list(
            self.withdrawals.find({"status": "pending"}).sort("created_at", ASCENDING)
        )

    def list_withdrawals(
        self, status: str = "all", limit: int = 100
    ) -> list[dict[str, Any]]:
        """Return withdrawals filtered by status for the Admin Dashboard."""
        if status == "all":
            query = {"status": {"$ne": "confirming"}}
        else:
            query = {"status": status}
        direction = ASCENDING if status == "pending" else DESCENDING
        return list(
            self.withdrawals.find(query).sort("created_at", direction)
        )[:limit]

    def resolve_withdrawal(
        self, identifier: str, new_status: str, admin_id: int
    ) -> dict[str, Any] | None:
        """Atomically approve or decline a pending withdrawal by WID or user_id."""
        cleaned = identifier.strip()
        or_filters: list[dict[str, Any]] = [{"wid": cleaned}]
        if re.fullmatch(r"-?\d+", cleaned):
            or_filters.append({"user_id": int(cleaned)})

        req = self.withdrawals.find_one_and_update(
            {"status": "pending", "$or": or_filters},
            {
                "$set": {
                    "status": new_status,
                    "processed_at": utc_now(),
                    "processed_by": admin_id,
                }
            },
            sort=[("created_at", ASCENDING)],
            return_document=ReturnDocument.AFTER,
        )
        if req is not None and new_status == "approved":
            self.bot_settings.update_one(
                {"_id": "bot_config"},
                {
                    "$inc": {"total_withdrawn": float(req.get("amount", 0.0))},
                    "$set": {"updated_at": utc_now()},
                },
            )
        return req

    def get_dashboard_stats(self) -> dict[str, Any]:
        """Compute aggregate analytics for the Admin Dashboard."""
        config = self.get_bot_config()
        all_users = list(self.users.find({}))
        all_withdrawals = list(self.withdrawals.find({}))
        total_referrals = self.referrals.count_documents({})

        banned_users = sum(1 for u in all_users if u.get("is_banned"))
        admin_users = sum(1 for u in all_users if u.get("is_admin"))
        total_balance = sum(float(u.get("balance", 0.0)) for u in all_users)
        total_locked = sum(float(u.get("locked_balance", 0.0)) for u in all_users)

        pending_w = [w for w in all_withdrawals if w.get("status") == "pending"]
        approved_w = [w for w in all_withdrawals if w.get("status") == "approved"]
        declined_w = [w for w in all_withdrawals if w.get("status") == "declined"]

        return {
            "total_users": len(all_users),
            "banned_users": banned_users,
            "admin_users": admin_users,
            "total_referrals": int(total_referrals),
            "total_coins_in_wallets": round(total_balance, 2),
            "total_locked_coins": round(total_locked, 2),
            "pending_withdrawals_count": len(pending_w),
            "pending_withdrawals_amount": round(
                sum(float(w.get("amount", 0.0)) for w in pending_w), 2
            ),
            "approved_withdrawals_count": len(approved_w),
            "approved_withdrawals_amount": round(
                sum(float(w.get("amount", 0.0)) for w in approved_w), 2
            ),
            "declined_withdrawals_count": len(declined_w),
            "total_requests": int(config.get("total_requests", 0)),
            "total_message_length": int(config.get("total_message_length", 0)),
        }

    def list_all_user_ids(self) -> list[int]:
        """Return all registered Telegram user IDs."""
        return [
            int(doc["telegram_id"])
            for doc in self.users.find({}, {"telegram_id": 1, "_id": 0})
        ]

    def count_users(self) -> int:
        """Return the total number of registered users."""
        return int(self.users.count_documents({}))

    def add_pending_delete(
        self, chat_id: int, message_id: int, delete_at: datetime
    ) -> None:
        """Record a message scheduled for auto-deletion."""
        self.pending_deletes.insert_one(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "delete_at": delete_at,
            }
        )

    def pop_due_deletes(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Fetch messages whose delete_at timestamp has passed."""
        cutoff = now or utc_now()
        return list(self.pending_deletes.find({"delete_at": {"$lte": cutoff}}))

    def remove_pending_delete(self, chat_id: int, message_id: int) -> None:
        """Remove a pending delete record once deleted."""
        self.pending_deletes.delete_many(
            {"chat_id": chat_id, "message_id": message_id}
        )

    def get_top_referrers(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return non-banned users ordered by highest referral_count."""
        users = [
            u
            for u in self.users.find({"is_banned": {"$ne": True}})
            if int(u.get("referral_count", 0) or 0) > 0
        ]
        users.sort(
            key=lambda u: (
                int(u.get("referral_count", 0) or 0),
                float(u.get("referral_earned", 0.0) or 0.0),
            ),
            reverse=True,
        )
        return users[:limit]

    def list_active_referrals_by_referrer(self, referrer_id: int) -> list[dict[str, Any]]:
        """List non-clawed-back referral records attributed to a referrer."""
        return list(
            self.referrals.find(
                {"referrer_id": int(referrer_id), "clawed_back": {"$ne": True}}
            )
        )

    def clawback_referral(self, referrer_id: int, referred_id: int, amount: float) -> bool:
        """Mark a referral clawed back once and deduct awarded points from referrer."""
        now = utc_now()
        updated_ref = self.referrals.find_one_and_update(
            {
                "referrer_id": int(referrer_id),
                "referred_id": int(referred_id),
                "clawed_back": {"$ne": True},
            },
            {"$set": {"clawed_back": True, "clawed_back_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if updated_ref is None:
            return False

        referrer = self.get_user(int(referrer_id))
        if referrer:
            new_bal = round(max(0.0, float(referrer.get("balance", 0.0)) - float(amount)), 4)
            new_cnt = max(0, int(referrer.get("referral_count", 0)) - 1)
            new_earned = round(max(0.0, float(referrer.get("referral_earned", 0.0)) - float(amount)), 4)
            self.users.update_one(
                {"telegram_id": int(referrer_id)},
                {
                    "$set": {
                        "balance": new_bal,
                        "referral_count": new_cnt,
                        "referral_earned": new_earned,
                        "updated_at": now,
                    }
                },
            )
        return True

    def check_rate_limit(
        self,
        user_id: int,
        min_cooldown_seconds: float = 0.0,
        max_per_minute: int = 30,
        now: datetime | None = None,
    ) -> bool:
        """Return True if user request is within configured rate limits; False if throttled."""
        if min_cooldown_seconds <= 0 and max_per_minute <= 0:
            return True

        current_time = now or utc_now()
        doc = self.rate_limits.find_one({"user_id": int(user_id)})
        if doc is None:
            try:
                self.rate_limits.insert_one(
                    {
                        "user_id": int(user_id),
                        "last_at": current_time,
                        "window_start": current_time,
                        "count": 1,
                    }
                )
            except DuplicateKeyError:
                pass
            return True

        last_at = doc.get("last_at")
        if isinstance(last_at, datetime):
            if last_at.tzinfo is None:
                last_at = last_at.replace(tzinfo=timezone.utc)
            if min_cooldown_seconds > 0 and (current_time - last_at).total_seconds() < min_cooldown_seconds:
                return False

        window_start = doc.get("window_start")
        count = int(doc.get("count", 0) or 0)
        if isinstance(window_start, datetime):
            if window_start.tzinfo is None:
                window_start = window_start.replace(tzinfo=timezone.utc)
            elapsed = (current_time - window_start).total_seconds()
        else:
            elapsed = 999.0

        if elapsed >= 60.0:
            self.rate_limits.update_one(
                {"user_id": int(user_id)},
                {
                    "$set": {
                        "last_at": current_time,
                        "window_start": current_time,
                        "count": 1,
                    }
                },
            )
            return True

        if max_per_minute > 0 and count >= int(max_per_minute):
            return False

        self.rate_limits.update_one(
            {"user_id": int(user_id)},
            {"$set": {"last_at": current_time}, "$inc": {"count": 1}},
        )
        return True

    def create_promo_code(
        self,
        code: str,
        reward: float,
        expires_hours: float = 0.0,
        allowed_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Create a new promo / gift code in MongoDB (no max_uses cap; 1x per user)."""
        cleaned = code.strip().upper()
        now = utc_now()
        expires_at = (
            now + timedelta(hours=float(expires_hours))
            if float(expires_hours or 0) > 0
            else None
        )
        doc = {
            "code": cleaned,
            "reward": round(max(0.0, float(reward)), 4),
            "allowed_user_id": int(allowed_user_id) if allowed_user_id else None,
            "used_count": 0,
            "active": True,
            "expires_at": expires_at,
            "created_at": now,
        }
        self.promo_codes.insert_one(doc)
        return doc

    def create_promo_codes_bulk(
        self,
        raw_codes: str,
        reward: float,
        expires_hours: float = 0.0,
        allowed_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Create multiple promo codes from newline-separated input with duplicate/format checks."""
        created: list[dict[str, Any]] = []
        duplicates: list[str] = []
        invalid: list[str] = []
        seen_in_batch: set[str] = set()

        for line in (raw_codes or "").splitlines():
            cleaned = line.strip().upper()
            if not cleaned:
                continue
            if not re.fullmatch(r"[A-Z0-9_-]{2,32}", cleaned):
                invalid.append(line.strip())
                continue
            if cleaned in seen_in_batch or self.promo_codes.find_one({"code": cleaned}):
                duplicates.append(cleaned)
                continue
            seen_in_batch.add(cleaned)
            try:
                doc = self.create_promo_code(
                    cleaned,
                    reward,
                    expires_hours=expires_hours,
                    allowed_user_id=allowed_user_id,
                )
                created.append(doc)
            except DuplicateKeyError:
                duplicates.append(cleaned)

        return {
            "created": created,
            "duplicates": duplicates,
            "invalid": invalid,
        }

    def list_promo_codes(self) -> list[dict[str, Any]]:
        """List all promo codes newest first."""
        return list(self.promo_codes.find({}).sort("created_at", DESCENDING))

    def toggle_promo_code(self, code: str) -> dict[str, Any] | None:
        """Toggle active status of a promo code."""
        cleaned = code.strip().upper()
        doc = self.promo_codes.find_one({"code": cleaned})
        if not doc:
            return None
        return self.promo_codes.find_one_and_update(
            {"code": cleaned},
            {"$set": {"active": not bool(doc.get("active", True))}},
            return_document=ReturnDocument.AFTER,
        )

    def delete_promo_code(self, code: str) -> None:
        """Delete a promo code and its claim records."""
        cleaned = code.strip().upper()
        self.promo_codes.delete_many({"code": cleaned})
        self.promo_claims.delete_many({"code": cleaned})

    def redeem_promo_code(
        self, user_id: int, code: str, now: datetime | None = None
    ) -> tuple[bool, str, float, float]:
        """Atomically redeem a promo code once per user within usage & expiry limits."""
        cleaned = code.strip().upper()
        if not cleaned:
            return False, "invalid", 0.0, 0.0

        current_time = now or utc_now()
        promo = self.promo_codes.find_one({"code": cleaned})
        if not promo or not promo.get("active", True):
            return False, "invalid", 0.0, 0.0

        expires_at = promo.get("expires_at")
        if isinstance(expires_at, datetime):
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if current_time > expires_at:
                return False, "expired", 0.0, 0.0

        target_uid = promo.get("allowed_user_id")
        if target_uid is not None and int(target_uid) != int(user_id):
            return False, "not_allowed", 0.0, 0.0

        try:
            self.promo_claims.insert_one(
                {"code": cleaned, "user_id": int(user_id), "claimed_at": current_time}
            )
        except DuplicateKeyError:
            return False, "already", 0.0, 0.0

        reward = float(promo.get("reward", 0.0))
        self.promo_codes.update_one(
            {"code": cleaned},
            {"$inc": {"used_count": 1}},
        )
        new_bal = self.add_balance(int(user_id), reward)
        return True, "ok", reward, new_bal

    def get_completed_task_ids(self, user_id: int) -> set[str]:
        """Return set of task IDs already claimed by the user."""
        return {
            str(doc["task_id"])
            for doc in self.task_claims.find({"user_id": int(user_id)})
        }

    def claim_task_reward(
        self, user_id: int, task_id: str, reward: float
    ) -> tuple[bool, float]:
        """Atomically claim a one-time task reward for a user."""
        try:
            self.task_claims.insert_one(
                {
                    "task_id": str(task_id),
                    "user_id": int(user_id),
                    "claimed_at": utc_now(),
                }
            )
        except DuplicateKeyError:
            return False, 0.0

        new_bal = self.add_balance(int(user_id), float(reward))
        return True, new_bal
