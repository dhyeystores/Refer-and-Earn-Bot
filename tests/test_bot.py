"""Unit and FastAPI integration tests using an in-memory MongoDB mock."""

from __future__ import annotations

import copy
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.db import BotDatabase
from app.main import app, get_db, get_tg_client


def _normalize_dt(val: Any) -> Any:
    if isinstance(val, datetime) and val.tzinfo is None:
        return val.replace(tzinfo=timezone.utc)
    return val


def _match_query(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        if key == "$or":
            if not any(_match_query(doc, sub) for sub in expected):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict):
            for op, target in expected.items():
                if op == "$gte":
                    if actual is None or _normalize_dt(actual) < _normalize_dt(target):
                        return False
                elif op == "$lte":
                    if actual is None or _normalize_dt(actual) > _normalize_dt(target):
                        return False
                elif op == "$ne":
                    if actual == target:
                        return False
                elif op == "$exists":
                    exists = key in doc
                    if exists != bool(target):
                        return False
                else:
                    raise NotImplementedError(f"Unsupported operator: {op}")
        else:
            if actual != expected:
                return False
    return True


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]], projection: dict[str, int] | None = None):
        self._docs = docs
        self._projection = projection

    def sort(self, field: str, direction: int = 1) -> "FakeCursor":
        self._docs.sort(key=lambda d: d.get(field), reverse=(direction < 0))
        return self

    def __iter__(self):
        for d in self._docs:
            if self._projection:
                out = {}
                for k, inc in self._projection.items():
                    if inc and k in d:
                        out[k] = d[k]
                yield out
            else:
                yield copy.deepcopy(d)


class FakeCollection:
    def __init__(self, name: str) -> None:
        self.name = name
        self._docs: list[dict[str, Any]] = []
        self._unique_indexes: list[tuple[str, ...]] = []

    def create_index(self, keys: list[tuple[str, int]], unique: bool = False) -> None:
        if unique:
            self._unique_indexes.append(tuple(k for k, _ in keys))

    def _check_unique(self, candidate: dict[str, Any], skip_idx: int | None = None) -> None:
        for fields in self._unique_indexes:
            vals = tuple(candidate.get(f) for f in fields)
            for idx, existing in enumerate(self._docs):
                if skip_idx is not None and idx == skip_idx:
                    continue
                if tuple(existing.get(f) for f in fields) == vals:
                    raise DuplicateKeyError(f"Duplicate key on {fields}")

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for d in self._docs:
            if _match_query(d, query):
                return copy.deepcopy(d)
        return None

    def find(
        self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None
    ) -> FakeCursor:
        q = query or {}
        matched = [copy.deepcopy(d) for d in self._docs if _match_query(d, q)]
        return FakeCursor(matched, projection)

    def insert_one(self, doc: dict[str, Any]) -> None:
        new_doc = copy.deepcopy(doc)
        self._check_unique(new_doc)
        self._docs.append(new_doc)

    def _apply_update(self, doc: dict[str, Any], update: dict[str, Any], is_insert: bool) -> None:
        if "$set" in update:
            for k, v in update["$set"].items():
                doc[k] = copy.deepcopy(v)
        if is_insert and "$setOnInsert" in update:
            for k, v in update["$setOnInsert"].items():
                doc.setdefault(k, copy.deepcopy(v))
        if "$inc" in update:
            for k, v in update["$inc"].items():
                doc[k] = doc.get(k, 0) + v

    def update_one(
        self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False
    ) -> None:
        self.find_one_and_update(query, update, upsert=upsert)

    def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
        sort: list[tuple[str, int]] | None = None,
        return_document: ReturnDocument = ReturnDocument.BEFORE,
    ) -> dict[str, Any] | None:
        matches = [
            (idx, d) for idx, d in enumerate(self._docs) if _match_query(d, query)
        ]
        if matches and sort:
            field, direction = sort[0]
            matches.sort(key=lambda pair: pair[1].get(field), reverse=(direction < 0))

        if matches:
            idx, doc = matches[0]
            before = copy.deepcopy(doc)
            self._apply_update(doc, update, is_insert=False)
            self._check_unique(doc, skip_idx=idx)
            return before if return_document == ReturnDocument.BEFORE else copy.deepcopy(doc)

        if not upsert:
            return None

        new_doc: dict[str, Any] = {}
        for k, v in query.items():
            if not k.startswith("$") and not isinstance(v, dict):
                new_doc[k] = copy.deepcopy(v)
        self._apply_update(new_doc, update, is_insert=True)
        self._check_unique(new_doc)
        self._docs.append(new_doc)
        return None if return_document == ReturnDocument.BEFORE else copy.deepcopy(new_doc)

    def delete_many(self, query: dict[str, Any]) -> None:
        self._docs = [d for d in self._docs if not _match_query(d, query)]

    def count_documents(self, query: dict[str, Any]) -> int:
        return sum(1 for d in self._docs if _match_query(d, query))


class FakeMongoDatabase:
    def __init__(self) -> None:
        self._collections: dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        if name not in self._collections:
            self._collections[name] = FakeCollection(name)
        return self._collections[name]

    def command(self, name: str) -> dict[str, Any]:
        if name == "ping":
            return {"ok": 1.0}
        raise NotImplementedError(name)


class FakeTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[dict[str, Any]] = []
        self.edited_messages: list[dict[str, Any]] = []
        self.copied_messages: list[dict[str, Any]] = []
        self.deleted_messages: list[dict[str, Any]] = []
        self.stickers: list[dict[str, Any]] = []
        self.callbacks: list[dict[str, Any]] = []
        self.webhooks: list[dict[str, Any]] = []
        self.my_commands_calls: list[list[dict[str, str]]] = []
        self.chat_members: dict[tuple[str | int, int], Any] = {}
        self.bad_chats: set[str | int] = set()
        self.chat_info: dict[str | int, dict[str, Any]] = {}
        self.user_avatars: dict[int, int] = {}
        self.created_invites: list[str | int] = []
        self._next_msg_id = 100

    async def send_message(self, chat_id: int | str, text: str, **kwargs: Any) -> dict[str, Any]:
        self._next_msg_id += 1
        entry = {"chat_id": chat_id, "text": text, "message_id": self._next_msg_id, **kwargs}
        self.sent_messages.append(entry)
        return {"ok": True, "result": {"message_id": self._next_msg_id}}

    async def edit_message_text(
        self, chat_id: int | str, message_id: int, text: str, **kwargs: Any
    ) -> dict[str, Any]:
        entry = {"chat_id": chat_id, "message_id": message_id, "text": text, **kwargs}
        self.edited_messages.append(entry)
        return {"ok": True, "result": {"message_id": message_id}}

    async def copy_message(
        self, chat_id: int | str, from_chat_id: int | str, message_id: int, **kwargs: Any
    ) -> dict[str, Any]:
        self._next_msg_id += 1
        entry = {
            "chat_id": chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
            **kwargs,
        }
        self.copied_messages.append(entry)
        return {"ok": True, "result": {"message_id": self._next_msg_id}}

    async def delete_message(self, chat_id: int | str, message_id: int) -> dict[str, Any]:
        self.deleted_messages.append({"chat_id": chat_id, "message_id": message_id})
        return {"ok": True, "result": True}

    async def send_sticker(self, chat_id: int | str, sticker: str) -> dict[str, Any]:
        self.stickers.append({"chat_id": chat_id, "sticker": sticker})
        return {"ok": True, "result": {"message_id": 999}}

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None, show_alert: bool = False
    ) -> dict[str, Any]:
        self.callbacks.append({"id": callback_query_id, "text": text, "show_alert": show_alert})
        return {"ok": True, "result": True}

    async def get_me(self) -> dict[str, Any]:
        return {"ok": True, "result": {"id": 999999, "username": "demoreferobot"}}

    async def get_user_profile_photos(
        self, user_id: int, limit: int = 1
    ) -> dict[str, Any]:
        count = self.user_avatars.get(user_id, 1)
        photos = [[{"file_id": f"photo_{user_id}"}]] if count > 0 else []
        return {"ok": True, "result": {"total_count": count, "photos": photos[:limit]}}

    async def get_chat_member(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        if chat_id in self.bad_chats:
            return {"ok": False, "description": "Chat not found"}
        default = (
            {"status": "administrator", "can_invite_users": True}
            if user_id == 999999
            else "member"
        )
        entry = self.chat_members.get((chat_id, user_id), default)
        if isinstance(entry, dict):
            return {"ok": True, "result": entry}
        return {"ok": True, "result": {"status": entry}}

    async def get_chat(self, chat_id: int | str) -> dict[str, Any]:
        if chat_id in self.bad_chats:
            return {"ok": False, "description": "Chat not found"}
        meta = dict(self.chat_info.get(chat_id) or {})
        meta.setdefault("id", chat_id)
        if isinstance(chat_id, str) and chat_id.startswith("@"):
            meta.setdefault("username", chat_id.lstrip("@"))
        return {"ok": True, "result": meta}

    async def create_chat_invite_link(
        self, chat_id: int | str, *, name: str | None = None
    ) -> dict[str, Any]:
        self.created_invites.append(chat_id)
        return {
            "ok": True,
            "result": {"invite_link": f"https://t.me/+auto_{abs(int(chat_id))}"},
        }

    async def set_webhook(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.webhooks.append({"url": url, **kwargs})
        return {"ok": True, "result": True}

    async def get_webhook_info(self) -> dict[str, Any]:
        url = self.webhooks[-1]["url"] if self.webhooks else ""
        return {"ok": True, "result": {"url": url, "pending_update_count": 0}}

    async def set_my_commands(
        self, commands: list[dict[str, str]], scope: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.my_commands_calls.append(commands)
        return {"ok": True, "result": True}

    async def get_my_commands(
        self, scope: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        latest = self.my_commands_calls[-1] if self.my_commands_calls else []
        return {"ok": True, "result": latest}


def make_settings(**overrides: Any) -> Settings:
    defaults = {
        "bot_token": "123:test-token",
        "owner_id": 1123135015,
        "mongodb_uri": "mongodb+srv://test",
        "mongodb_db_name": "test_db",
        "webhook_secret": "super-secret-token",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def msg_update(
    user_id: int,
    text: str,
    *,
    first_name: str = "Alice",
    username: str | None = "alice",
    message_id: int = 1,
    reply_to_message: dict[str, Any] | None = None,
    contact: dict[str, Any] | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "message_id": message_id,
        "from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username},
        "chat": {"id": user_id, "type": "private"},
        "text": text,
    }
    if reply_to_message is not None:
        msg["reply_to_message"] = reply_to_message
    if contact is not None:
        msg["contact"] = contact
    return {"update_id": 1, "message": msg}


def cb_update(
    user_id: int, data: str, *, first_name: str = "Alice", username: str | None = "alice"
) -> dict[str, Any]:
    return {
        "update_id": 2,
        "callback_query": {
            "id": "cb_1",
            "from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username},
            "message": {"message_id": 50, "chat": {"id": user_id, "type": "private"}},
            "data": data,
        },
    }


class ReferBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = make_settings()
        self.mongo = FakeMongoDatabase()
        self.db = BotDatabase(self.mongo, self.settings)
        self.db.ensure_indexes()
        self.db.update_bot_config({"video_delete_seconds": 0, "bot_username": "demoreferobot"})
        self.tg = FakeTelegramClient()

        from app.config import get_settings as config_get_settings
        from app.handlers.common import _synced_commands_cache

        _synced_commands_cache.clear()
        app.dependency_overrides[config_get_settings] = lambda: self.settings
        app.dependency_overrides[get_db] = lambda: self.db
        app.dependency_overrides[get_tg_client] = lambda: self.tg
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def post_update(self, payload: dict[str, Any]) -> Any:
        return self.client.post(
            "/api/webhook",
            json=payload,
            headers={"X-Telegram-Bot-Api-Secret-Token": self.settings.webhook_secret},
        )

    def _authenticate_dashboard(self) -> None:
        res = self.client.post(
            "/api/admin/auth/setup",
            json={
                "owner_id": self.settings.owner_id,
                "bot_token": self.settings.bot_token,
                "password": "secret-password-123",
            },
        )
        self.assertEqual(res.status_code, 200)

    def test_health_and_webhook_secret_enforcement(self) -> None:
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["database"], "connected")

        bad = self.client.post("/api/webhook", json=msg_update(10, "/start"))
        self.assertEqual(bad.status_code, 401)

        setup_res = self.client.get(
            f"/api/setup-webhook?secret={self.settings.webhook_secret}"
        )
        self.assertEqual(setup_res.status_code, 200)
        self.assertEqual(len(self.tg.webhooks), 1)
        self.assertTrue(self.tg.webhooks[0]["url"].endswith("/api/webhook"))

    def test_monetary_referral_channels_history_and_list(self) -> None:
        self.db.update_bot_config({"membership_channels": ["@chan1", "@chan2"], "ref_bonus": 5.0})
        self.post_update(msg_update(100, "/start", first_name="Ref", username="ref100"))

        # Referred user hasn't joined channels yet -> pending referral, no balance credited yet
        self.tg.chat_members[("@chan1", 201)] = "left"
        self.tg.chat_members[("@chan2", 201)] = "member"
        self.post_update(msg_update(201, "/start 100", first_name="U201", username="u201"))
        self.assertEqual(self.db.get_user(100)["balance"], 5.0)
        self.assertTrue(any("join the required" in m["text"].lower() for m in self.tg.sent_messages))

        # User joins both channels and taps ✅ Check -> referral credited & history added
        self.tg.chat_members[("@chan1", 201)] = "member"
        self.post_update(cb_update(201, "/joined", first_name="U201", username="u201"))

        # Duplicate / self-referral attempts ignored
        self.post_update(msg_update(201, "/start 100", first_name="U201"))
        self.post_update(msg_update(100, "/start 100", first_name="Ref"))

        ref_user = self.db.get_user(100)
        self.assertEqual(ref_user["referral_count"], 1)
        self.assertEqual(ref_user["referral_earned"], 5.0)
        self.assertEqual(ref_user["balance"], 10.0)
        self.assertEqual(len(ref_user["history"]), 2)

        # Referral menu & list (Reply Keyboard)
        self.post_update(msg_update(100, "🔗 Invite", first_name="Ref", username="ref100"))
        self.assertIn("Invited: <b>1</b>", self.tg.sent_messages[-1]["text"])
        self.assertIn("keyboard", self.tg.sent_messages[-1]["reply_markup"])
        self.post_update(msg_update(100, "👥 Recent Invites", first_name="Ref", username="ref100"))
        self.assertIn("U201", self.tg.sent_messages[-1]["text"])

    def test_daily_bonus_history_and_cooldown(self) -> None:
        self.post_update(msg_update(300, "/start"))
        self.tg.sent_messages.clear()

        self.post_update(cb_update(300, "/bonus"))
        self.assertIn("+10 PTS added!", self.tg.sent_messages[-1]["text"])
        u = self.db.get_user(300)
        self.assertEqual(u["balance"], 15.0)
        self.assertEqual(len(u["history"]), 2)

        # Immediate second claim hits cooldown
        self.post_update(msg_update(300, "/bonus"))
        self.assertIn("Bonus already claimed", self.tg.sent_messages[-1]["text"])
        self.assertEqual(self.db.get_user(300)["balance"], 15.0)

    def test_monetary_withdraw_confirm_lock_approve_and_reject(self) -> None:
        owner = self.settings.owner_id
        self.db.update_bot_config({"public_log_channel": "@payouts_pub", "welcome_bonus_enabled": False})
        self.post_update(msg_update(400, "/start"))

        # Zero balance check
        self.post_update(cb_update(400, "/withdraw"))
        self.assertIn("no points available", self.tg.sent_messages[-1]["text"])

        # Credit 200 PTS via admin /ChangeBal
        self.post_update(msg_update(owner, "/ChangeBal", first_name="Owner"))
        self.post_update(msg_update(owner, "400", first_name="Owner"))
        self.post_update(msg_update(owner, "200", first_name="Owner"))
        self.assertEqual(self.db.get_user(400)["balance"], 200.0)

        # Wallet required before withdrawal
        self.post_update(msg_update(400, "/withdraw"))
        self.assertIn("set your UPI ID", self.tg.sent_messages[-1]["text"])

        # Set wallet
        self.post_update(cb_update(400, "/setwallet"))
        self.post_update(msg_update(400, "alice@upi"))
        self.assertEqual(self.db.get_user(400)["wallet"], "alice@upi")

        # Profile shows points, referrals, wallet; History shows admin credit
        self.post_update(msg_update(400, "💰 Balance"))
        self.assertIn("200 PTS", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(400, "🕒 Activity"))
        self.assertIn("Admin:", self.tg.sent_messages[-1]["text"])

        # Withdraw amount below min rejected
        self.post_update(msg_update(400, "/withdraw"))
        self.post_update(msg_update(400, "10"))
        self.assertIn("Minimum withdrawal", self.tg.sent_messages[-1]["text"])

        # Valid withdraw amount (75 PTS) -> Reply Keyboard Confirmation -> Confirm -> Locked Balance
        self.post_update(msg_update(400, "/withdraw"))
        self.post_update(msg_update(400, "75"))
        confirm_msg = self.tg.sent_messages[-1]
        self.assertIn("Confirm Withdrawal", confirm_msg["text"])
        self.assertIn("keyboard", confirm_msg["reply_markup"])
        wid1 = self.db.get_user(400)["pending_state"]["wid"]

        self.post_update(msg_update(400, "☑️ Confirm Withdrawal"))
        u400 = self.db.get_user(400)
        self.assertEqual(u400["balance"], 125.0)
        self.assertEqual(u400["locked_balance"], 75.0)

        # Reject refunds locked balance back to available balance
        self.post_update(cb_update(owner, f"/decline {wid1}", first_name="Owner"))
        u400 = self.db.get_user(400)
        self.assertEqual(u400["balance"], 200.0)
        self.assertEqual(u400["locked_balance"], 0.0)

        # Second withdrawal (100 PTS) -> Confirm -> Approve -> deducts locked, logs public payout
        self.post_update(msg_update(400, "/withdraw"))
        self.post_update(msg_update(400, "100"))
        wid2 = self.db.get_user(400)["pending_state"]["wid"]
        self.post_update(msg_update(400, "☑️ Confirm Withdrawal"))
        self.post_update(cb_update(owner, f"/approve {wid2}", first_name="Owner"))

        u400 = self.db.get_user(400)
        self.assertEqual(u400["balance"], 100.0)
        self.assertEqual(u400["locked_balance"], 0.0)
        self.assertEqual(self.db.get_bot_config()["total_withdrawn"], 100.0)
        self.assertTrue(
            any(m["chat_id"] == "@payouts_pub" and "Hidden" in m["text"] for m in self.tg.sent_messages)
        )

    def test_admin_security_ban_support_faqs_broadcast_stats(self) -> None:
        owner = self.settings.owner_id
        self.post_update(msg_update(500, "/iamadmin"))
        self.assertFalse(self.db.is_user_admin(500))

        self.post_update(msg_update(owner, "/AddAdmin", first_name="Owner"))
        self.post_update(msg_update(owner, "500", first_name="Owner"))
        self.assertTrue(self.db.is_user_admin(500))

        self.post_update(msg_update(600, "/start"))
        self.post_update(msg_update(500, "/ban"))
        self.post_update(msg_update(500, "600"))
        self.assertTrue(self.db.get_user(600)["is_banned"])

        self.tg.sent_messages.clear()
        self.post_update(msg_update(600, "/profile"))
        self.assertIn("suspended", self.tg.sent_messages[-1]["text"].lower())

        self.post_update(msg_update(500, "/unban"))
        self.post_update(msg_update(500, "600"))

        # FAQs and Support -> Reply (via Reply Keyboard)
        self.post_update(msg_update(600, "💬 Support"))
        self.post_update(msg_update(600, "Help with payout", message_id=77))
        self.assertEqual(self.tg.copied_messages[-1]["chat_id"], owner)
        self.post_update(msg_update(600, "❓ FAQs"))
        self.assertIn("FAQs", self.tg.sent_messages[-1]["text"])
        self.assertIn("keyboard", self.tg.sent_messages[-1]["reply_markup"])
        self.post_update(cb_update(600, "/FAQs 0"))
        self.assertIn("Answer:", self.tg.sent_messages[-1]["text"])

        self.post_update(cb_update(owner, "/reply 600", first_name="Owner"))
        self.post_update(msg_update(owner, "Resolved!", message_id=88, first_name="Owner"))
        self.assertEqual(self.tg.copied_messages[-1]["chat_id"], 600)

        # Public statistics & owner stats
        self.post_update(cb_update(600, "/statistics"))
        self.assertIn("Users:", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(owner, "/stats", first_name="Owner"))
        self.assertIn("Bot Live Stats", self.tg.sent_messages[-1]["text"])

        self.tg.copied_messages.clear()
        self.post_update(
            msg_update(
                owner,
                "/broadcast",
                first_name="Owner",
                reply_to_message={"message_id": 99, "text": "Hello all"},
            )
        )
        self.assertEqual(len(self.tg.copied_messages), self.db.count_users())

    def test_dynamic_texts_buttons_and_faqs_via_web_admin(self) -> None:
        self._authenticate_dashboard()

        # Customize button label, profile text, bonus text, and FAQs dynamically
        upd = self.client.put(
            "/api/admin/settings",
            json={
                "bot_name": "CashFlow Club",
                "coin_name": "CASH",
                "currency_symbol": "$",
                "coin_to_inr_rate": 0.01,
                "wallet_type": "PayPal Email",
                "texts": {
                    "btn_profile": "💰 My Points",
                    "txt_profile": "CUSTOM_POINTS {first_name}: {balance} {coin_name} | {wallet_type}: {wallet}",
                },
                "faqs": [{"question": "Payout speed?", "answer": "Instant within 5 mins."}],
            },
        )
        self.assertEqual(upd.status_code, 200)

        self.post_update(msg_update(900, "/start", first_name="Zoe"))
        # Persistent Reply Keyboard home menu uses the renamed dynamic button label
        kb = self.tg.sent_messages[-1]["reply_markup"]["keyboard"]
        self.assertEqual(kb[0][0]["text"], "💰 My Points")

        # Clicking the renamed button routes to /profile and renders the custom template
        self.post_update(msg_update(900, "💰 My Points", first_name="Zoe"))
        self.assertEqual(
            self.tg.sent_messages[-1]["text"],
            "CUSTOM_POINTS Zoe: 5 CASH | PayPal Email: not set",
        )

        # Custom FAQ renders cleanly via Reply Keyboard tap
        self.post_update(msg_update(900, "❓ FAQs", first_name="Zoe"))
        self.post_update(msg_update(900, "1. Payout speed?", first_name="Zoe"))
        self.assertIn("Instant within 5 mins.", self.tg.sent_messages[-1]["text"])

    def test_web_admin_auth_and_magic_link(self) -> None:
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)
        self.assertEqual(self.client.get("/admin").status_code, 200)
        self._authenticate_dashboard()
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)

        self.client.post("/api/admin/auth/logout")
        self.post_update(msg_update(self.settings.owner_id, "/panel", first_name="Owner"))
        url_btn = self.tg.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0]["url"]
        token = parse_qs(urlparse(url_btn).query)["token"][0]

        magic_resp = self.client.get(f"/admin?token={token}", follow_redirects=False)
        self.assertEqual(magic_resp.status_code, 302)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)

    def test_web_admin_users_points_and_withdrawals(self) -> None:
        self._authenticate_dashboard()
        self.post_update(msg_update(950, "/start", first_name="Buyer", username="buyer950"))

        bal_res = self.client.post(
            "/api/admin/users/950/balance",
            json={"mode": "set", "amount": 150, "notify": True},
        )
        self.assertEqual(bal_res.status_code, 200)
        self.assertEqual(bal_res.json()["balance"], 150.0)

        users_res = self.client.get("/api/admin/users?search=buyer950")
        self.assertEqual(users_res.status_code, 200)
        self.assertEqual(users_res.json()["users"][0]["balance"], 150.0)

        self.post_update(msg_update(950, "/setwallet"))
        self.post_update(msg_update(950, "buyer@upi"))
        self.post_update(msg_update(950, "/withdraw"))
        self.post_update(msg_update(950, "80"))
        wid = self.db.get_user(950)["pending_state"]["wid"]
        self.post_update(msg_update(950, "☑️ Confirm Withdrawal"))

        self.assertEqual(self.db.get_user(950)["balance"], 70.0)
        self.assertEqual(self.db.get_user(950)["locked_balance"], 80.0)

        dec_res = self.client.post(f"/api/admin/withdrawals/{wid}/decline")
        self.assertEqual(dec_res.status_code, 200)
        self.assertEqual(self.db.get_user(950)["balance"], 150.0)
        self.assertEqual(self.db.get_user(950)["locked_balance"], 0.0)

    def test_cron_cleanup_and_vercel_rewrite_middleware(self) -> None:
        past = datetime.now(timezone.utc) - timedelta(seconds=10)
        self.db.add_pending_delete(1234, 555, past)
        res = self.client.get("/api/cron/cleanup")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["deleted"], 1)

        from api.index import app as vercel_app

        wrapped_client = TestClient(vercel_app)
        self.assertEqual(wrapped_client.get("/api/index.py?__path=/").status_code, 200)
        self.assertEqual(
            wrapped_client.get("/api/index.py?__path=/api/admin/auth/status").status_code, 200
        )

    def test_auto_commands_on_start_and_web_admin_management(self) -> None:
        # First /start automatically calls setMyCommands once
        self.post_update(msg_update(970, "/start"))
        self.assertEqual(len(self.tg.my_commands_calls), 1)
        self.assertTrue(any(c["command"] == "start" for c in self.tg.my_commands_calls[0]))

        # Subsequent /start skips duplicate setMyCommands calls
        self.post_update(msg_update(971, "/start"))
        self.assertEqual(len(self.tg.my_commands_calls), 1)

        # Web Admin updates commands & descriptions -> immediately syncs to Telegram
        self._authenticate_dashboard()
        bad_res = self.client.put(
            "/api/admin/settings",
            json={"bot_commands": [{"command": "Bad-Cmd!", "description": "Invalid"}]},
        )
        self.assertEqual(bad_res.status_code, 400)

        custom_cmds = [
            {"command": "start", "description": "Launch menu"},
            {"command": "bonus", "description": "Grab daily reward"},
        ]
        ok_res = self.client.put(
            "/api/admin/settings",
            json={"bot_commands": custom_cmds, "auto_sync_commands": True},
        )
        self.assertEqual(ok_res.status_code, 200)
        self.assertTrue(ok_res.json()["commands_sync"]["ok"])
        self.assertEqual(self.tg.my_commands_calls[-1], custom_cmds)

        # Manual sync endpoint also pushes commands
        sync_res = self.client.post("/api/admin/commands/sync")
        self.assertEqual(sync_res.status_code, 200)
        self.assertTrue(sync_res.json()["ok"])
        self.assertEqual(self.tg.my_commands_calls[-1], custom_cmds)

    def test_anti_fake_captcha_phone_and_ip_verification(self) -> None:
        self._authenticate_dashboard()
        # Enable all 3 verification methods + prefix/country & duplicate guards
        cfg_res = self.client.put(
            "/api/admin/settings",
            json={
                "verify_captcha_enabled": True,
                "verify_phone_enabled": True,
                "verify_phone_block_duplicates": True,
                "verify_phone_allowed_prefixes": "+91",
                "verify_ip_enabled": True,
                "verify_ip_block_duplicates": True,
                "verify_ip_allowed_countries": "IN",
            },
        )
        self.assertEqual(cfg_res.status_code, 200)
        self.db.update_bot_config({"public_base_url": "https://refer-opal.vercel.app"})

        # Register verified referrer 1000
        self.post_update(msg_update(1000, "/start", first_name="Ref"))
        self.db.mark_captcha_verified(1000)
        self.db.mark_phone_verified(1000, "+919999999999")
        self.db.mark_ip_verified(1000, "10.0.0.1", "IN")

        # New user 1001 starts with referral -> gated by Step 1 (Captcha); referral NOT credited yet
        self.post_update(msg_update(1001, "/start 1000", first_name="RealUser"))
        self.assertEqual(self.db.get_user(1000)["referral_count"], 0)
        self.assertIn("Human Verification", self.tg.sent_messages[-1]["text"])

        # Wrong captcha rejected; refresh captcha works; right code moves to Step 2 (Phone)
        self.post_update(msg_update(1001, "WRONG1"))
        self.assertIn("Incorrect code", self.tg.sent_messages[-1]["text"])
        self.post_update(cb_update(1001, "/newCaptcha"))
        code = self.db.get_user(1001)["pending_state"]["code"]
        self.post_update(msg_update(1001, code))
        self.assertTrue(self.db.get_user(1001)["captcha_verified"])
        self.assertIn("Phone Verification", self.tg.sent_messages[-1]["text"])

        # Spoofed contact (different user_id), disallowed country, and duplicate phone rejected
        self.post_update(
            msg_update(1001, "", contact={"user_id": 9999, "phone_number": "+918888888888"})
        )
        self.assertIn("own contact", self.tg.sent_messages[-1]["text"])

        self.post_update(
            msg_update(1001, "", contact={"user_id": 1001, "phone_number": "+14155550100"})
        )
        self.assertIn("not eligible", self.tg.sent_messages[-1]["text"])

        self.post_update(
            msg_update(1001, "", contact={"user_id": 1001, "phone_number": "+919999999999"})
        )
        self.assertIn("already registered", self.tg.sent_messages[-1]["text"])

        # Valid unique +91 phone moves to Step 3 (Web IP Check)
        self.post_update(
            msg_update(1001, "", contact={"user_id": 1001, "phone_number": "+918888888888"})
        )
        self.assertTrue(self.db.get_user(1001)["phone_verified"])
        ip_prompt = self.tg.sent_messages[-1]
        self.assertIn("Connection Verification", ip_prompt["text"])
        verify_url = ip_prompt["reply_markup"]["inline_keyboard"][0][0]["url"]
        verify_token = parse_qs(urlparse(verify_url).query)["token"][0]

        # Blocked country (US) & duplicate IP (10.0.0.1) rejected with 403;
        # duplicate IP immediately bans user 1001 so switching IP later is also blocked!
        bad_country = self.client.get(
            f"/verify-ip?token={verify_token}",
            headers={"x-forwarded-for": "10.0.0.2", "x-vercel-ip-country": "US"},
        )
        self.assertEqual(bad_country.status_code, 403)
        self.assertFalse(self.db.get_user(1001)["is_banned"])

        dup_ip = self.client.get(
            f"/verify-ip?token={verify_token}",
            headers={"x-forwarded-for": "10.0.0.1", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(dup_ip.status_code, 403)
        self.assertTrue(self.db.get_user(1001)["is_banned"])
        self.assertIsNone(self.db.get_user(1001).get("pending_referrer_id"))
        self.assertEqual(self.db.get_user(1000)["referral_count"], 0)

        # Retry from a new IP & Telegram /start both blocked because 1001 is banned
        retry_ip = self.client.get(
            f"/verify-ip?token={verify_token}",
            headers={"x-forwarded-for": "10.0.0.2", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(retry_ip.status_code, 403)
        self.post_update(msg_update(1001, "/start", first_name="RealUser"))
        self.assertIn("suspended", self.tg.sent_messages[-1]["text"])

        # Clean user 1002 passes Captcha + Phone + unique IN IP -> verified & credits referrer 1000
        self.post_update(msg_update(1002, "/start 1000", first_name="CleanUser", username="clean1002"))
        code_1002 = self.db.get_user(1002)["pending_state"]["code"]
        self.post_update(msg_update(1002, code_1002, first_name="CleanUser", username="clean1002"))
        self.post_update(
            msg_update(
                1002,
                "",
                first_name="CleanUser",
                username="clean1002",
                contact={"user_id": 1002, "phone_number": "+917777777777"},
            )
        )
        ip_prompt_2 = self.tg.sent_messages[-1]
        verify_url_2 = ip_prompt_2["reply_markup"]["inline_keyboard"][0][0]["url"]
        verify_token_2 = parse_qs(urlparse(verify_url_2).query)["token"][0]
        # VPN header blocked with 403
        vpn_res = self.client.get(
            f"/verify-ip?token={verify_token_2}",
            headers={"x-forwarded-for": "10.0.0.2", "x-vercel-ip-country": "IN", "x-vpn-detected": "1"},
        )
        self.assertEqual(vpn_res.status_code, 403)
        # Clean GET renders browser fingerprint page, then POST completes IP + device check
        page_2 = self.client.get(
            f"/verify-ip?token={verify_token_2}",
            headers={"x-forwarded-for": "10.0.0.2", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(page_2.status_code, 200)
        ok_ip = self.client.post(
            "/verify-ip",
            json={"token": verify_token_2, "device_hash": "dev_unique_1002"},
            headers={"x-forwarded-for": "10.0.0.2", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(ok_ip.status_code, 200)
        self.assertTrue(self.db.get_user(1002)["ip_verified"])
        self.assertEqual(self.db.get_user(1000)["referral_count"], 1)
        self.assertEqual(self.db.get_user(1000)["balance"], 10.0)

        # Admin reset-verify clears flags
        rst = self.client.post("/api/admin/users/1002/reset-verify")
        self.assertEqual(rst.status_code, 200)
        u1002 = self.db.get_user(1002)
        self.assertFalse(u1002["captcha_verified"])
        self.assertFalse(u1002["phone_verified"])
        self.assertFalse(u1002["ip_verified"])

    def test_force_sub_public_private_channels_and_groups(self) -> None:
        self._authenticate_dashboard()
        res = self.client.put(
            "/api/admin/settings",
            json={
                "force_sub_enabled": True,
                "membership_channels": [
                    {
                        "chat_id": "@pub_chan",
                        "title": "Public Channel",
                        "invite_link": "",
                        "kind": "public_channel",
                    },
                    {
                        "chat_id": "-100111222333",
                        "title": "Private Channel",
                        "invite_link": "",
                        "kind": "private_channel",
                    },
                    {
                        "chat_id": "-100444555666",
                        "title": "VIP Private Group",
                        "invite_link": "https://t.me/+vipgroup",
                        "kind": "private_group",
                    },
                ],
            },
        )
        self.assertEqual(res.status_code, 200)

        # User missing private channel & restricted (not member) in private group
        self.tg.chat_members[("@pub_chan", 1100)] = "member"
        self.tg.chat_members[(-100111222333, 1100)] = "left"
        self.tg.chat_members[(-100444555666, 1100)] = {
            "status": "restricted",
            "is_member": False,
        }
        self.post_update(msg_update(1100, "/start", first_name="GroupUser"))

        prompt = self.tg.sent_messages[-1]
        kb = prompt["reply_markup"]["inline_keyboard"]
        urls = [btn["url"] for row in kb for btn in row if "url" in btn]
        self.assertIn("https://t.me/+auto_100111222333", urls)
        self.assertIn("https://t.me/+vipgroup", urls)
        # Public channel already joined, so only the 2 unjoined private chats shown
        self.assertEqual(len(urls), 2)

        # User joins both private chats and taps ✅ Check
        self.tg.chat_members[(-100111222333, 1100)] = "member"
        self.tg.chat_members[(-100444555666, 1100)] = "member"
        self.post_update(cb_update(1100, "/joined", first_name="GroupUser"))
        self.assertTrue(
            any("Welcome to" in m["text"] for m in self.tg.sent_messages)
        )

        # Disabling force_sub_enabled bypasses checks immediately
        self.client.put("/api/admin/settings", json={"force_sub_enabled": False})
        self.tg.chat_members[("@pub_chan", 1101)] = "left"
        self.post_update(msg_update(1101, "/start", first_name="Bypass"))
        self.assertIn("Welcome to", self.tg.sent_messages[-1]["text"])

    def test_old_user_gate_welcome_bonus_and_referrer_fsub(self) -> None:
        self._authenticate_dashboard()
        res = self.client.put(
            "/api/admin/settings",
            json={
                "force_sub_enabled": True,
                "membership_channels": [
                    {
                        "chat_id": "@gate_chan",
                        "title": "Gate Channel",
                        "invite_link": "",
                        "kind": "public_channel",
                    }
                ],
                "verify_captcha_enabled": True,
                "welcome_bonus_enabled": True,
                "welcome_bonus": 7.5,
                "ref_bonus": 10.0,
                "referral_require_referred_fsub": True,
                "referral_require_referrer_fsub": True,
            },
        )
        self.assertEqual(res.status_code, 200)

        # 1) Seed an old unverified user with stale /wallet pending_state in DB
        self.db.users.insert_one(
            {
                "telegram_id": 2000,
                "username": "olduser",
                "first_name": "OldUser",
                "balance": 12.0,
                "captcha_verified": False,
                "phone_verified": False,
                "ip_verified": False,
                "welcome_bonus_claimed": False,
                "pending_state": {"cmd": "/wallet", "step": "await_input"},
            }
        )
        self.tg.chat_members[("@gate_chan", 2000)] = "left"

        # Old user tries /profile, arbitrary text, and stale /wallet -> all blocked by Force-Sub
        self.post_update(msg_update(2000, "/profile", first_name="OldUser"))
        kb1 = self.tg.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        self.assertTrue(any("Gate Channel" in btn.get("text", "") for row in kb1 for btn in row))
        self.post_update(msg_update(2000, "TOLD_WALLET_TEXT", first_name="OldUser"))
        kb2 = self.tg.sent_messages[-1]["reply_markup"]["inline_keyboard"]
        self.assertTrue(any("Gate Channel" in btn.get("text", "") for row in kb2 for btn in row))
        self.assertNotEqual(self.db.get_user(2000).get("wallet"), "TOLD_WALLET_TEXT")

        # Old user joins Force-Sub -> still blocked on /profile by Captcha verification
        self.tg.chat_members[("@gate_chan", 2000)] = "member"
        self.post_update(msg_update(2000, "/profile", first_name="OldUser"))
        self.assertIn("Human Verification", self.tg.sent_messages[-1]["text"])

        # Completes captcha -> now can use /profile
        code_2000 = self.db.get_user(2000)["pending_state"]["code"]
        self.post_update(msg_update(2000, code_2000, first_name="OldUser"))
        self.assertTrue(self.db.get_user(2000)["captcha_verified"])
        self.post_update(msg_update(2000, "/profile", first_name="OldUser"))
        self.assertIn("Your Balance", self.tg.sent_messages[-1]["text"])
        self.assertIn("12 PTS", self.tg.sent_messages[-1]["text"])

        # 2) New referred user 2001 starts BEFORE joining Force-Sub & BEFORE verification
        #    -> receives welcome bonus (7.5) immediately once, even while blocked at Force-Sub!
        self.tg.chat_members[("@gate_chan", 2001)] = "left"
        # Simulate referrer 2000 leaving Force-Sub before 2001 completes verification
        self.tg.chat_members[("@gate_chan", 2000)] = "left"

        self.post_update(msg_update(2001, "/start 2000", first_name="NewRef"))
        u2001 = self.db.get_user(2001)
        self.assertEqual(u2001["balance"], 7.5)
        self.assertTrue(u2001["welcome_bonus_claimed"])
        self.assertTrue(
            any(m["chat_id"] == 2001 and "7.5" in m["text"] for m in self.tg.sent_messages)
        )

        # Repeating /start must NOT duplicate welcome bonus
        self.post_update(msg_update(2001, "/start", first_name="NewRef"))
        self.assertEqual(self.db.get_user(2001)["balance"], 7.5)

        # User 2001 joins Force-Sub & passes captcha; referrer 2000 is NOT in Force-Sub -> no credit
        self.tg.chat_members[("@gate_chan", 2001)] = "member"
        self.post_update(cb_update(2001, "/joined", first_name="NewRef"))
        code_2001 = self.db.get_user(2001)["pending_state"]["code"]
        self.post_update(msg_update(2001, code_2001, first_name="NewRef"))
        self.assertEqual(self.db.get_user(2000)["balance"], 12.0)
        self.assertEqual(self.db.get_user(2000).get("referral_count", 0), 0)
        self.assertTrue(
            any(
                m["chat_id"] == 2000 and "missed" in m["text"].lower()
                for m in self.tg.sent_messages
            )
        )

        # 3) Referrer 2000 rejoins Force-Sub -> new referred user 2002 credits referrer 2000
        #    Also test referral_require_referred_fsub=False credits immediately on /start when unverified?
        #    No: verification gate still delays referral until verified unless captcha disabled too;
        #    let's disable captcha so 2002 credits immediately on /start even while not in fsub!
        self.client.put(
            "/api/admin/settings",
            json={
                "verify_captcha_enabled": False,
                "referral_require_referred_fsub": False,
                "referral_require_referrer_fsub": True,
            },
        )
        self.tg.chat_members[("@gate_chan", 2000)] = "member"
        self.tg.chat_members[("@gate_chan", 2002)] = "left"
        self.post_update(msg_update(2002, "/start 2000", first_name="FastRef"))
        self.assertEqual(self.db.get_user(2002)["balance"], 7.5)
        self.assertEqual(self.db.get_user(2000)["balance"], 22.0)
        self.assertEqual(self.db.get_user(2000)["referral_count"], 1)

    def test_account_profile_gate_and_admin_verification_toggles(self) -> None:
        owner = self.settings.owner_id
        # Seed valid referrer 3000
        self.post_update(msg_update(3000, "/start", first_name="ValidRef", username="validref"))
        self.assertEqual(self.db.get_user(3000)["balance"], 5.0)

        # User 3001 has NO avatar, NO username, and a 1-char nickname -> NO ENTRY & NO welcome bonus
        self.tg.user_avatars[3001] = 0
        self.post_update(msg_update(3001, "/start 3000", first_name="X", username=None))
        blocked_msg = self.tg.sent_messages[-1]
        self.assertIn("Profile Requirements Not Met", blocked_msg["text"])
        self.assertIn("Profile Photo", blocked_msg["text"])
        self.assertIn("@Username", blocked_msg["text"])
        self.assertIn("Valid Nickname", blocked_msg["text"])
        self.assertEqual(self.db.get_user(3001)["balance"], 0.0)
        self.assertFalse(self.db.get_user(3001)["profile_verified"])

        # Trying /profile directly is also blocked (even for old users)
        self.post_update(msg_update(3001, "/profile", first_name="X", username=None))
        self.assertIn("Profile Requirements Not Met", self.tg.sent_messages[-1]["text"])

        # Adds username & valid nickname, still no avatar -> /checkProfile stays blocked
        self.post_update(cb_update(3001, "/checkProfile", first_name="RealNick", username="realnick"))
        self.assertTrue(self.tg.callbacks[-1]["show_alert"])
        self.assertEqual(self.db.get_user(3001)["balance"], 0.0)

        # Adds avatar -> /checkProfile passes, awards welcome bonus, shows menu & credits referrer 3000
        self.tg.user_avatars[3001] = 1
        self.post_update(cb_update(3001, "/checkProfile", first_name="RealNick", username="realnick"))
        self.assertTrue(self.db.get_user(3001)["profile_verified"])
        self.assertEqual(self.db.get_user(3001)["balance"], 5.0)
        self.assertEqual(self.db.get_user(3000)["referral_count"], 1)
        self.assertEqual(self.db.get_user(3000)["balance"], 10.0)

        # If an existing/old user later removes their @username, they lose access immediately
        self.post_update(msg_update(3001, "/profile", first_name="RealNick", username=None))
        self.assertIn("Profile Requirements Not Met", self.tg.sent_messages[-1]["text"])

        # Admin Telegram Reply Keyboard toggles: single method vs all 3 at once
        self.post_update(msg_update(owner, "/admin", first_name="Owner"))
        self.post_update(msg_update(owner, "🛡️ Verification Settings", first_name="Owner"))
        self.assertIn("Verification &amp; Profile Gate", self.tg.sent_messages[-1]["text"])
        self.assertIn("keyboard", self.tg.sent_messages[-1]["reply_markup"])

        # Toggle single Captcha ON via Reply Keyboard button text
        self.post_update(msg_update(owner, "1️⃣ Captcha: ❌ OFF", first_name="Owner"))
        cfg = self.db.get_bot_config()
        self.assertTrue(cfg["verify_captcha_enabled"])
        self.assertFalse(cfg["verify_phone_enabled"])
        self.assertFalse(cfg["verify_ip_enabled"])

        # Enable all 3 verification methods at once via Reply Keyboard
        self.post_update(msg_update(owner, "🛡️ Enable All 3", first_name="Owner"))
        cfg = self.db.get_bot_config()
        self.assertTrue(cfg["verify_captcha_enabled"])
        self.assertTrue(cfg["verify_phone_enabled"])
        self.assertTrue(cfg["verify_ip_enabled"])

        # User 3002 starts -> gets Step 1/3 (Captcha); /profile is blocked until all 3 pass
        self.post_update(msg_update(3002, "/start", first_name="AllThree", username="allthree"))
        self.assertIn("Step 1/3", self.tg.sent_messages[-1]["text"])
        code_3002 = self.db.get_user(3002)["pending_state"]["code"]
        self.post_update(msg_update(3002, code_3002, first_name="AllThree", username="allthree"))

        # After Captcha -> Step 2/3 (Phone); trying /profile now still blocks at Phone
        self.assertIn("Step 2/3", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(3002, "/profile", first_name="AllThree", username="allthree"))
        self.assertIn("Step 2/3", self.tg.sent_messages[-1]["text"])
        self.post_update(
            msg_update(
                3002,
                "",
                first_name="AllThree",
                username="allthree",
                contact={"user_id": 3002, "phone_number": "+919123456789"},
            )
        )

        # After Phone -> Step 3/3 (Web IP); trying /profile now still blocks at Web IP
        self.assertIn("Step 3/3", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(3002, "/profile", first_name="AllThree", username="allthree"))
        self.assertIn("Step 3/3", self.tg.sent_messages[-1]["text"])

        # Completing Web IP + device fingerprint unlocks the bot
        ip_msg_3 = self.tg.sent_messages[-1]
        v_url_3 = ip_msg_3["reply_markup"]["inline_keyboard"][0][0]["url"]
        v_tok_3 = parse_qs(urlparse(v_url_3).query)["token"][0]
        page_3 = self.client.get(
            f"/verify-ip?token={v_tok_3}",
            headers={"x-forwarded-for": "10.0.0.99", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(page_3.status_code, 200)
        res_3 = self.client.post(
            "/verify-ip",
            json={"token": v_tok_3, "device_hash": "dev_allthree_3002"},
            headers={"x-forwarded-for": "10.0.0.99", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(res_3.status_code, 200)
        self.post_update(msg_update(3002, "/profile", first_name="AllThree", username="allthree"))
        self.assertIn("Your Balance", self.tg.sent_messages[-1]["text"])

        # /admin Reply Keyboard menu & Web Dashboard must not include a Broadcast button
        self.post_update(msg_update(owner, "/admin", first_name="Owner"))
        admin_kb = self.tg.sent_messages[-1]["reply_markup"]["keyboard"]
        admin_labels = [btn.get("text", "") for row in admin_kb for btn in row]
        self.assertFalse(any("Broadcast" in lbl for lbl in admin_labels))
        dash_html = self.client.get("/admin").text
        self.assertNotIn("sendBroadcast", dash_html)

        # Disable all 3 at once, then turn on Phone only
        self.post_update(cb_update(owner, "/toggleVerify all_off", first_name="Owner"))
        self.post_update(cb_update(owner, "/toggleVerify phone", first_name="Owner"))
        cfg = self.db.get_bot_config()
        self.assertFalse(cfg["verify_captcha_enabled"])
        self.assertTrue(cfg["verify_phone_enabled"])
        self.assertFalse(cfg["verify_ip_enabled"])

    def test_no_owner_error_spam_and_flexible_log_chat_targets(self) -> None:
        from app.handlers import router as router_mod

        # 1) Unhandled exceptions must NOT send duck sticker or "Hey Owner" error messages
        orig_dispatch = router_mod._dispatch_command

        async def _boom(*_args: Any, **_kwargs: Any) -> bool:
            raise ConnectionError("Simulated ConnectError")

        router_mod._dispatch_command = _boom
        try:
            self.post_update(msg_update(4000, "/start", first_name="ErrUser", username="erruser"))
        finally:
            router_mod._dispatch_command = orig_dispatch

        self.assertEqual(len(self.tg.stickers), 0)
        self.assertFalse(
            any("Hey Owner" in m["text"] or "Got Error" in m["text"] for m in self.tg.sent_messages)
        )

        # 2) Forum log target using "-100.../topic" sends new-user, referral, support & withdrawal logs
        #    with message_thread_id set
        self._authenticate_dashboard()
        res = self.client.put(
            "/api/admin/settings",
            json={
                "log_chat_id": "-100777888999/42",
                "log_topic_id": "",
            },
        )
        self.assertEqual(res.status_code, 200)

        self.tg.sent_messages.clear()
        self.tg.copied_messages.clear()

        # Referrer 4000 (new) + referred 4001 -> forum gets New User + Referral Credited logs
        self.post_update(msg_update(4000, "/start", first_name="RefFour", username="reffour"))
        self.post_update(msg_update(4001, "/start 4000", first_name="RefChild", username="refchild"))
        forum_msgs = [
            m
            for m in self.tg.sent_messages
            if m.get("chat_id") == -100777888999 and m.get("message_thread_id") == 42
        ]
        self.assertTrue(any("New" in m["text"] and "User" in m["text"] for m in forum_msgs))
        self.assertTrue(any("Referral Credited" in m["text"] for m in forum_msgs))

        # Support copy routes to forum topic too
        self.post_update(cb_update(4001, "/support", first_name="RefChild", username="refchild"))
        self.post_update(msg_update(4001, "Need payout help", first_name="RefChild", username="refchild"))
        self.assertEqual(self.tg.copied_messages[-1]["chat_id"], -100777888999)
        self.assertEqual(self.tg.copied_messages[-1]["message_thread_id"], 42)

        # 3) Channel / Group / User PM log targets also resolve cleanly
        self.client.put(
            "/api/admin/settings",
            json={"log_chat_id": "https://t.me/c/99887766/77"},
        )
        self.post_update(msg_update(4002, "/start", first_name="TopicLink", username="topiclink"))
        self.assertTrue(
            any(
                m.get("chat_id") == -10099887766 and m.get("message_thread_id") == 77
                for m in self.tg.sent_messages
            )
        )

        # User PM target
        self.client.put(
            "/api/admin/settings",
            json={"log_chat_id": "555000", "log_topic_id": ""},
        )
        self.post_update(msg_update(4003, "/start", first_name="PmTarget", username="pmtarget"))
        self.assertTrue(
            any(
                m.get("chat_id") == 555000 and m.get("message_thread_id") is None
                for m in self.tg.sent_messages
            )
        )

    def test_fraud_engagement_wallet_locks_and_csv_exports(self) -> None:
        self._authenticate_dashboard()
        # Configure streak, tasks, blocked VoIP prefix, clawback, and strict wallet/rate rules
        res = self.client.put(
            "/api/admin/settings",
            json={
                "force_sub_enabled": True,
                "membership_channels": [{"chat_id": "@audit_ch", "title": "Audit Ch", "kind": "public_channel"}],
                "referral_clawback_enabled": True,
                "streak_bonus_enabled": True,
                "streak_bonus_step": 2.0,
                "streak_max_days": 5,
                "verify_phone_enabled": False,
                "verify_phone_blocked_prefixes": "+1800",
                "verify_ip_enabled": False,
                "wallet_block_duplicates": True,
                "wallet_lock_on_pending_withdraw": True,
                "allow_multiple_pending_withdrawals": False,
                "rate_limit_max_per_minute": 30,
                "tasks": [
                    {
                        "id": "t_join",
                        "title": "Sponsor Channel",
                        "url": "https://t.me/sponsor_ch",
                        "check_chat_id": "@sponsor_ch",
                        "reward": 15.0,
                        "active": True,
                    }
                ],
            },
        )
        self.assertEqual(res.status_code, 200)

        # 1) Promo code CRUD & /redeem (no max_uses cap; 1x per user)
        p_res = self.client.post(
            "/api/admin/promo-codes",
            json={"code": "LAUNCH25", "reward": 25.0, "expires_hours": 0},
        )
        self.assertEqual(p_res.status_code, 200)

        self.tg.chat_members[("@audit_ch", 5000)] = "member"
        self.post_update(msg_update(5000, "/start", first_name="Leader", username="leader5000"))
        self.post_update(msg_update(5000, "/redeem LAUNCH25", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["balance"], 30.0)
        # Duplicate redeem by same user rejected
        self.post_update(msg_update(5000, "/redeem LAUNCH25", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["balance"], 30.0)

        # 2) Task / Offer Wall (/tasks -> /claimTask checks channel membership & prevents double claim)
        self.tg.chat_members[("@sponsor_ch", 5000)] = "left"
        self.post_update(cb_update(5000, "/claimTask t_join", first_name="Leader", username="leader5000"))
        self.assertTrue(self.tg.callbacks[-1]["show_alert"])
        self.tg.chat_members[("@sponsor_ch", 5000)] = "member"
        self.post_update(cb_update(5000, "/claimTask t_join", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["balance"], 45.0)
        # Second claim denied
        self.post_update(cb_update(5000, "/claimTask t_join", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["balance"], 45.0)

        # 3) Progressive Streak Bonus (simulate yesterday claim -> Day 2 gets +2 extra = 12 PTS)
        self.post_update(msg_update(5000, "/bonus", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["bonus_streak"], 1)
        self.assertEqual(self.db.get_user(5000)["balance"], 55.0)
        yesterday = datetime.now(timezone.utc) - timedelta(hours=25)
        self.db.users.update_one({"telegram_id": 5000}, {"$set": {"bonus_last_time": yesterday}})
        self.post_update(msg_update(5000, "/bonus", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["bonus_streak"], 2)
        self.assertEqual(self.db.get_user(5000)["balance"], 67.0)
        self.assertIn("Streak: Day 2", self.tg.sent_messages[-1]["text"])

        # 4) Referral + Leaderboard + Referral Clawback on Withdrawal Approval
        self.tg.chat_members[("@audit_ch", 5001)] = "member"
        self.post_update(msg_update(5001, "/start 5000", first_name="RefSub", username="refsub"))
        self.assertEqual(self.db.get_user(5000)["referral_count"], 1)
        self.assertEqual(self.db.get_user(5000)["balance"], 72.0)

        self.post_update(msg_update(5000, "/top", first_name="Leader", username="leader5000"))
        self.assertIn("Top Referrers Leaderboard", self.tg.sent_messages[-1]["text"])
        self.assertIn("Leader", self.tg.sent_messages[-1]["text"])

        # 5) Duplicate Wallet block + Single Pending Withdrawal + Wallet Lock
        self.post_update(msg_update(5000, "/setwallet", first_name="Leader", username="leader5000"))
        self.post_update(msg_update(5000, "shared@upi", first_name="Leader", username="leader5000"))
        self.assertEqual(self.db.get_user(5000)["wallet"], "shared@upi")

        # User 5001 tries same wallet case-insensitively -> blocked!
        self.post_update(msg_update(5001, "/setwallet", first_name="RefSub", username="refsub"))
        self.post_update(msg_update(5001, "SHARED@UPI", first_name="RefSub", username="refsub"))
        self.assertIsNone(self.db.get_user(5001)["wallet"])
        self.assertIn("already linked", self.tg.sent_messages[-1]["text"])

        # User 5000 starts a 50 PTS withdrawal -> pending locks wallet & blocks 2nd withdrawal
        self.post_update(msg_update(5000, "💸 Withdraw", first_name="Leader", username="leader5000"))
        self.post_update(msg_update(5000, "50", first_name="Leader", username="leader5000"))
        wid = self.db.get_user(5000)["pending_state"]["wid"]
        self.post_update(msg_update(5000, "☑️ Confirm Withdrawal", first_name="Leader", username="leader5000"))

        self.post_update(msg_update(5000, "/setwallet", first_name="Leader", username="leader5000"))
        self.assertIn("cannot change", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(5000, "/withdraw", first_name="Leader", username="leader5000"))
        self.assertIn("already have a pending", self.tg.sent_messages[-1]["text"])

        # Referred user 5001 leaves Force-Sub -> approving withdrawal claws back 5 PTS from 5000
        self.tg.chat_members[("@audit_ch", 5001)] = "left"
        bal_before = self.db.get_user(5000)["balance"]  # 22.0 available (50 locked)
        app_res = self.client.post(f"/api/admin/withdrawals/{wid}/approve")
        self.assertEqual(app_res.status_code, 200)
        self.assertEqual(app_res.json()["clawback"]["count"], 1)
        self.assertEqual(self.db.get_user(5000)["balance"], bal_before - 5.0)
        self.assertEqual(self.db.get_user(5000)["referral_count"], 0)

        # 6) Browser Fingerprint duplicate auto-ban & Disposable phone prefix check
        self.client.put(
            "/api/admin/settings",
            json={"verify_ip_enabled": True, "verify_phone_enabled": False},
        )
        self.tg.chat_members[("@audit_ch", 5002)] = "member"
        self.post_update(msg_update(5002, "/start", first_name="DevTwo", username="devtwo"))
        tok_5002 = parse_qs(urlparse(self.tg.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0]["url"]).query)["token"][0]
        self.assertEqual(
            self.client.post(
                "/verify-ip",
                json={"token": tok_5002, "device_hash": "shared_fp_hash"},
                headers={
                    "x-forwarded-for": "10.0.50.1",
                    "x-vercel-ip-country": "IN",
                    "x-vercel-ip-country-region": "GJ",
                    "x-vercel-ip-city": "Vadodara",
                },
            ).status_code,
            200,
        )
        # Verify GeoIP2 region stored and returned in Admin Panel users API & summary
        self.assertEqual(self.db.get_user(5002)["verified_region"], "Vadodara, GJ, IN")
        users_geo = self.client.get("/api/admin/users?search=Vadodara")
        self.assertEqual(users_geo.status_code, 200)
        self.assertEqual(users_geo.json()["users"][0]["telegram_id"], 5002)
        self.assertTrue(
            any(r["region"] == "Vadodara, GJ, IN" for r in users_geo.json()["region_summary"])
        )
        self.tg.chat_members[("@audit_ch", 5003)] = "member"
        self.post_update(msg_update(5003, "/start", first_name="DevThree", username="devthree"))
        tok_5003 = parse_qs(urlparse(self.tg.sent_messages[-1]["reply_markup"]["inline_keyboard"][0][0]["url"]).query)["token"][0]
        # Different IP, SAME browser fingerprint -> banned!
        dev_dup = self.client.post(
            "/verify-ip",
            json={"token": tok_5003, "device_hash": "shared_fp_hash"},
            headers={"x-forwarded-for": "10.0.50.2", "x-vercel-ip-country": "IN"},
        )
        self.assertEqual(dev_dup.status_code, 403)
        self.assertTrue(self.db.get_user(5003)["is_banned"])

        # Disposable VoIP prefix blocked
        self.client.put(
            "/api/admin/settings",
            json={"verify_ip_enabled": False, "verify_phone_enabled": True},
        )
        self.tg.chat_members[("@audit_ch", 5004)] = "member"
        self.post_update(msg_update(5004, "/start", first_name="VoipUser", username="voipuser"))
        self.post_update(
            msg_update(
                5004,
                "",
                first_name="VoipUser",
                username="voipuser",
                contact={"user_id": 5004, "phone_number": "+18005550199"},
            )
        )
        self.assertFalse(self.db.get_user(5004)["phone_verified"])
        self.assertIn("not eligible", self.tg.sent_messages[-1]["text"])

        # 7) CSV Exports
        csv_u = self.client.get("/api/admin/export/users.csv")
        self.assertEqual(csv_u.status_code, 200)
        self.assertIn("telegram_id,first_name", csv_u.text)
        self.assertIn("5000", csv_u.text)
        csv_w = self.client.get("/api/admin/export/withdrawals.csv")
        self.assertEqual(csv_w.status_code, 200)
        self.assertIn("wid,user_id", csv_w.text)
        self.assertIn(wid, csv_w.text)

        # 8) Rate limiting throttle check
        self.client.put("/api/admin/settings", json={"rate_limit_max_per_minute": 2})
        self.post_update(msg_update(5000, "/top", first_name="Leader", username="leader5000"))
        self.post_update(msg_update(5000, "/top", first_name="Leader", username="leader5000"))
        self.post_update(msg_update(5000, "/top", first_name="Leader", username="leader5000"))
        self.assertIn("Slow down", self.tg.sent_messages[-1]["text"])

    def test_no_password_change_and_nonblocking_admin_ip_verify(self) -> None:
        self._authenticate_dashboard()
        # 1) Change Dashboard Password UI & API endpoint are removed
        dash = self.client.get("/admin").text
        self.assertNotIn("changeDashboardPassword", dash)
        self.assertNotIn("Change Dashboard Password", dash)
        pw_res = self.client.post("/api/admin/auth/password", json={"new_password": "newpass123"})
        self.assertIn(pw_res.status_code, (404, 405))

        # 2) Admin /start with verify_ip_enabled is NEVER blocked, yet gets non-blocking IP check
        self.client.put(
            "/api/admin/settings",
            json={
                "verify_ip_enabled": True,
                "verify_ip_allowed_countries": "IN",
                "verify_ip_block_vpn": True,
                "verify_ip_block_duplicates": True,
            },
        )
        owner = self.settings.owner_id
        self.post_update(msg_update(owner, "/start", first_name="Owner", username="owner"))
        # Home Menu sent immediately (not blocked) AND non-blocking Verify Admin IP prompt sent
        self.assertTrue(
            any("Welcome" in m["text"] and "keyboard" in (m.get("reply_markup") or {}) for m in self.tg.sent_messages)
        )
        admin_ip_msg = [m for m in self.tg.sent_messages if "Verify Admin IP" in str(m.get("reply_markup"))]
        self.assertTrue(len(admin_ip_msg) >= 1)
        url = admin_ip_msg[-1]["reply_markup"]["inline_keyboard"][0][0]["url"]
        tok = parse_qs(urlparse(url).query)["token"][0]

        # Even from VPN / disallowed country / duplicate device, admin IP is recorded and NOT blocked
        res = self.client.post(
            "/verify-ip",
            json={"token": tok, "device_hash": "admin_dev"},
            headers={
                "x-forwarded-for": "10.0.99.9",
                "x-vercel-ip-country": "US",
                "x-vercel-ip-country-region": "CA",
                "x-vercel-ip-city": "Mountain View",
                "x-vpn-detected": "1",
            },
        )
        self.assertEqual(res.status_code, 200)
        owner_doc = self.db.get_user(owner)
        self.assertTrue(owner_doc["ip_verified"])
        self.assertEqual(owner_doc["verified_ip"], "10.0.99.9")
        self.assertEqual(owner_doc["verified_region"], "Mountain View, CA, US")
        self.assertFalse(owner_doc["is_banned"])

    def test_bulk_promo_codes_and_combined_channel_management(self) -> None:
        self._authenticate_dashboard()
        owner = self.settings.owner_id

        # 1) Dashboard has no Max Uses input
        dash_html = self.client.get("/admin").text
        self.assertNotIn("promoMaxUsesInput", dash_html)
        self.assertIn("bulkChannelsInput", dash_html)

        # 2) Bulk Promo Code Creation (valid, in-batch duplicate, DB duplicate, invalid line)
        res1 = self.client.post(
            "/api/admin/promo-codes",
            json={
                "code": "WELCOME50\nBONUS100\n\nWELCOME50\nbad code!\nNEWUSER25",
                "reward": 15.0,
                "expires_hours": 0,
            },
        )
        self.assertEqual(res1.status_code, 200)
        body1 = res1.json()
        self.assertEqual(body1["created_count"], 3)
        self.assertEqual(
            [c["code"] for c in body1["created"]],
            ["WELCOME50", "BONUS100", "NEWUSER25"],
        )
        self.assertEqual(body1["duplicates"], ["WELCOME50"])
        self.assertEqual(body1["invalid"], ["bad code!"])

        # Re-submitting an existing DB code is rejected as duplicate
        res_dup = self.client.post(
            "/api/admin/promo-codes",
            json={"code": "WELCOME50\nBONUS100", "reward": 15.0, "expires_hours": 0},
        )
        self.assertEqual(res_dup.status_code, 400)
        self.assertIn("WELCOME50", res_dup.json()["detail"])

        # Multiple users can redeem the same promo code (no max_uses), each user only once
        self.post_update(msg_update(6001, "/start", first_name="U1", username="u6001"))
        self.post_update(msg_update(6002, "/start", first_name="U2", username="u6002"))
        self.post_update(msg_update(6003, "/start", first_name="U3", username="u6003"))
        for uid in (6001, 6002, 6003):
            self.post_update(msg_update(uid, "/redeem WELCOME50", first_name=f"User{uid}", username=f"u{uid}"))
            self.assertEqual(self.db.get_user(uid)["balance"], 20.0)
            # Second redeem by same user blocked
            self.post_update(msg_update(uid, "/redeem WELCOME50", first_name=f"User{uid}", username=f"u{uid}"))
            self.assertEqual(self.db.get_user(uid)["balance"], 20.0)

        # 3) Combined /channels Bulk Add + Bot Admin Permission Verification
        self.tg.chat_info["@chan_ok"] = {"type": "channel", "title": "Main Channel"}
        self.tg.chat_info[-100777111] = {"type": "supergroup", "title": "Main Group"}
        self.tg.chat_info["@chan_noadmin"] = {"type": "channel", "title": "No Admin Chan"}
        self.tg.chat_members[("@chan_noadmin", 999999)] = "member"
        self.tg.bad_chats.add("@chan_dead")

        self.post_update(msg_update(owner, "/channels", first_name="Owner"))
        self.assertIn("Channel &amp; Group Management", self.tg.sent_messages[-1]["text"])
        self.post_update(msg_update(owner, "➕ Bulk Add Channels / Groups", first_name="Owner"))
        self.post_update(
            msg_update(
                owner,
                "https://t.me/chan_ok\n"
                "-100777111 https://t.me/+grp777\n"
                "https://t.me/chan_noadmin\n"
                "https://t.me/chan_dead\n"
                "https://t.me/chan_ok\n"
                "not_a_valid_link",
                first_name="Owner",
            )
        )
        bulk_reply = self.tg.sent_messages[-1]["text"]
        self.assertIn("Added: <b>2</b>", bulk_reply)
        self.assertIn("Main Channel", bulk_reply)
        self.assertIn("Main Group", bulk_reply)
        self.assertIn("lacks administrator rights", bulk_reply)
        self.assertIn("Inaccessible", bulk_reply)
        self.assertIn("duplicate", bulk_reply.lower())
        self.assertIn("Invalid", bulk_reply)

        channels = self.db.get_bot_config()["membership_channels"]
        self.assertEqual(len(channels), 2)

        # 4) Quick Check All Channels detects when bot loses admin rights
        self.tg.chat_members[(-100777111, 999999)] = "left"
        self.post_update(msg_update(owner, "🔍 Check All Channels", first_name="Owner"))
        chk_txt = self.tg.sent_messages[-1]["text"]
        self.assertIn("Total: <b>2</b> | Valid: <b>1</b> | Issues: <b>1</b>", chk_txt)
        self.assertIn("not a member", chk_txt.lower())

        # Also verify Web Admin endpoints for bulk-add and check-all
        web_chk = self.client.post("/api/admin/channels/check-all")
        self.assertEqual(web_chk.status_code, 200)
        self.assertEqual(len(web_chk.json()["valid"]), 1)
        self.assertEqual(len(web_chk.json()["invalid"]), 1)

    def test_user_restricted_promo_code(self) -> None:
        self._authenticate_dashboard()

        # Create a promo code restricted to user 6001 via Web Admin API
        res = self.client.post(
            "/api/admin/promo-codes",
            json={
                "code": "VIP6001",
                "reward": 5.0,
                "expires_hours": 0,
                "allowed_user_id": 6001,
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["created_count"], 1)
        self.assertEqual(body["created"][0]["allowed_user_id"], 6001)

        # Register user 6002 and user 6001 with valid profile (>= 2 char nickname, username, avatar)
        for uid in (6002, 6001):
            self.post_update(msg_update(uid, "/start", first_name=f"User{uid}", username=f"user{uid}"))

        # User 6002 tries to redeem VIP6001 -> rejected without consuming
        self.tg.sent_messages.clear()
        self.post_update(msg_update(6002, "/redeem VIP6001", first_name="User6002", username="user6002"))
        self.assertTrue(any("reserved for another user" in m["text"] for m in self.tg.sent_messages))
        self.assertEqual(float(self.db.get_user(6002)["balance"]), 5.0)

        # User 6001 redeems VIP6001 -> succeeds once
        self.tg.sent_messages.clear()
        self.post_update(msg_update(6001, "/redeem VIP6001", first_name="User6001", username="user6001"))
        self.assertTrue(any("VIP6001" in m["text"] and "5" in m["text"] for m in self.tg.sent_messages))
        self.assertEqual(float(self.db.get_user(6001)["balance"]), 10.0)

        # User 6001 tries to redeem VIP6001 a second time -> rejected as already used
        self.tg.sent_messages.clear()
        self.post_update(msg_update(6001, "/redeem VIP6001", first_name="User6001", username="user6001"))
        self.assertTrue(any("already used" in m["text"] for m in self.tg.sent_messages))
        self.assertEqual(float(self.db.get_user(6001)["balance"]), 10.0)

    def test_bonus_removed_from_menu_and_mobile_dashboard(self) -> None:
        self.tg.sent_messages.clear()
        self.post_update(msg_update(6101, "/start", first_name="MobileUser", username="mobile6101"))
        kb_msgs = [
            m for m in self.tg.sent_messages
            if isinstance(m.get("reply_markup"), dict) and "keyboard" in m["reply_markup"]
        ]
        self.assertTrue(kb_msgs)
        all_buttons = [
            btn["text"] if isinstance(btn, dict) else btn
            for row in kb_msgs[-1]["reply_markup"]["keyboard"]
            for btn in row
        ]
        self.assertNotIn("🎁 Bonus", all_buttons)
        self.assertIn("💰 Balance", all_buttons)

        dash_html = self.client.get("/admin").text
        self.assertIn("@media (max-width: 640px)", dash_html)
        self.assertIn("mobile-only", dash_html)


if __name__ == "__main__":
    unittest.main()
