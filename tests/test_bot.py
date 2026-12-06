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
        self.copied_messages: list[dict[str, Any]] = []
        self.deleted_messages: list[dict[str, Any]] = []
        self.stickers: list[dict[str, Any]] = []
        self.callbacks: list[dict[str, Any]] = []
        self.webhooks: list[dict[str, Any]] = []
        self.chat_members: dict[tuple[str | int, int], str] = {}
        self._next_msg_id = 100

    async def send_message(self, chat_id: int | str, text: str, **kwargs: Any) -> dict[str, Any]:
        self._next_msg_id += 1
        entry = {"chat_id": chat_id, "text": text, "message_id": self._next_msg_id, **kwargs}
        self.sent_messages.append(entry)
        return {"ok": True, "result": {"message_id": self._next_msg_id}}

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
        return {"ok": True, "result": {"username": "demoreferobot"}}

    async def get_chat_member(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        status = self.chat_members.get((chat_id, user_id), "member")
        return {"ok": True, "result": {"status": status}}

    async def set_webhook(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.webhooks.append({"url": url, **kwargs})
        return {"ok": True, "result": True}

    async def get_webhook_info(self) -> dict[str, Any]:
        url = self.webhooks[-1]["url"] if self.webhooks else ""
        return {"ok": True, "result": {"url": url, "pending_update_count": 0}}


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
) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "message_id": message_id,
        "from": {"id": user_id, "is_bot": False, "first_name": first_name, "username": username},
        "chat": {"id": user_id, "type": "private"},
        "text": text,
    }
    if reply_to_message is not None:
        msg["reply_to_message"] = reply_to_message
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
        # Disable sleep in tests by default unless specifically testing auto-delete
        self.db.update_bot_config({"video_delete_seconds": 0, "bot_username": "demoreferobot"})
        self.tg = FakeTelegramClient()

        from app.config import get_settings as config_get_settings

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

    def test_referral_deduplication_and_video_unlock(self) -> None:
        self.assertEqual(self.post_update(msg_update(100, "/start", first_name="Ref")).status_code, 200)

        for uid in (201, 202, 203):
            self.post_update(msg_update(uid, "/start 100", first_name=f"U{uid}"))

        self.post_update(msg_update(201, "/start 100", first_name="U201"))
        self.post_update(msg_update(100, "/start 100", first_name="Ref"))

        ref_user = self.db.get_user(100)
        self.assertIsNotNone(ref_user)
        self.assertEqual(ref_user["referral_count"], 3)
        self.assertEqual(ref_user["balance"], 3.0)

        self.tg.sent_messages.clear()
        self.post_update(msg_update(100, "/checkrefs"))
        self.assertIn("3 of 15", self.tg.sent_messages[-1]["text"])

        self.post_update(cb_update(100, "/getvideo"))
        self.assertTrue(any("Congrats! You've unlocked" in m["text"] for m in self.tg.sent_messages))
        self.assertEqual(self.db.get_user(100)["unlocked_video_index"], 1)

    def test_daily_bonus_and_cooldown(self) -> None:
        self.post_update(msg_update(300, "/start"))
        self.tg.sent_messages.clear()

        self.post_update(msg_update(300, "/bonus"))
        self.assertIn("Bonus Claimed!", self.tg.sent_messages[-1]["text"])
        self.assertEqual(self.db.get_user(300)["balance"], 10.0)

        self.post_update(msg_update(300, "/bonus"))
        self.assertIn("Bonus Already Claimed!", self.tg.sent_messages[-1]["text"])
        self.assertEqual(self.db.get_user(300)["balance"], 10.0)

    def test_wallet_withdraw_approve_and_decline_refund(self) -> None:
        owner = self.settings.owner_id
        self.post_update(msg_update(400, "/start"))

        self.post_update(msg_update(400, "/withdraw"))
        self.assertIn("haven't set your UPI ID", self.tg.sent_messages[-1]["text"])

        self.post_update(cb_update(400, "/wallet"))
        self.post_update(msg_update(400, "alice@upi"))
        self.assertEqual(self.db.get_user(400)["wallet"], "alice@upi")

        self.post_update(msg_update(400, "/withdraw"))
        self.assertIn("need at least 100 YEY", self.tg.sent_messages[-1]["text"])

        self.post_update(msg_update(owner, "/ChangeBal", first_name="Owner"))
        self.post_update(msg_update(owner, "400", first_name="Owner"))
        self.post_update(msg_update(owner, "200", first_name="Owner"))
        self.assertEqual(self.db.get_user(400)["balance"], 200.0)

        self.post_update(cb_update(400, "✅ Withdraw Balance"))
        self.assertEqual(self.db.get_user(400)["balance"], 100.0)
        pending = self.db.list_pending_withdrawals()
        self.assertEqual(len(pending), 1)
        wid1 = pending[0]["wid"]

        self.post_update(cb_update(owner, f"/decline {wid1}", first_name="Owner"))
        self.assertEqual(self.db.get_user(400)["balance"], 200.0)
        self.assertEqual(len(self.db.list_pending_withdrawals()), 0)

        self.post_update(msg_update(400, "/withdraw"))
        self.assertEqual(self.db.get_user(400)["balance"], 100.0)
        self.post_update(msg_update(owner, "/pending", first_name="Owner"))
        self.assertIn("Pending Withdrawal Requests", self.tg.sent_messages[-1]["text"])

        self.post_update(msg_update(owner, "/approve 400", first_name="Owner"))
        self.assertEqual(len(self.db.list_pending_withdrawals()), 0)
        self.assertTrue(
            any("has been approved!" in m["text"] and m["chat_id"] == 400 for m in self.tg.sent_messages)
        )

    def test_admin_security_ban_report_reply_broadcast_stats(self) -> None:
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
        self.post_update(msg_update(600, "/balance"))
        self.assertIn("banned", self.tg.sent_messages[-1]["text"].lower())

        self.post_update(msg_update(500, "/unban"))
        self.post_update(msg_update(500, "600"))
        self.post_update(msg_update(600, "/report"))
        self.post_update(msg_update(600, "Help with payout", message_id=77))
        self.assertEqual(self.tg.copied_messages[-1]["chat_id"], owner)
        self.assertEqual(self.tg.copied_messages[-1]["message_id"], 77)

        self.post_update(cb_update(owner, "/reply 600", first_name="Owner"))
        self.post_update(msg_update(owner, "Resolved!", message_id=88, first_name="Owner"))
        self.assertEqual(self.tg.copied_messages[-1]["chat_id"], 600)
        self.assertEqual(self.tg.copied_messages[-1]["message_id"], 88)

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

        self.post_update(msg_update(owner, "/stats", first_name="Owner"))
        self.assertIn("Bot Live Stats", self.tg.sent_messages[-1]["text"])

    def test_cron_cleanup_deletes_expired_messages(self) -> None:
        past = datetime.now(timezone.utc) - timedelta(seconds=10)
        self.db.add_pending_delete(1234, 555, past)
        res = self.client.get("/api/cron/cleanup")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["deleted"], 1)
        self.assertEqual(self.tg.deleted_messages, [{"chat_id": 1234, "message_id": 555}])

    def test_getvideo_auto_delete_executes_when_enabled(self) -> None:
        self.db.update_bot_config({"video_delete_seconds": 1})
        self.post_update(msg_update(800, "/start"))
        for uid in (801, 802, 803):
            self.post_update(msg_update(uid, "/start 800"))

        self.post_update(msg_update(800, "/getvideo"))
        self.assertEqual(len(self.tg.deleted_messages), 1)
        self.assertEqual(len(self.db.pop_due_deletes()), 0)

    def test_web_admin_auth_and_magic_link(self) -> None:
        # Unauthenticated overview rejected
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)
        self.assertEqual(self.client.get("/admin").status_code, 200)

        # Bad setup token rejected
        bad_setup = self.client.post(
            "/api/admin/auth/setup",
            json={"owner_id": 999, "bot_token": "wrong", "password": "secret-password"},
        )
        self.assertEqual(bad_setup.status_code, 403)

        # Valid setup authenticates and sets cookie
        self._authenticate_dashboard()
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)

        # Logout clears access; login restores it
        self.client.post("/api/admin/auth/logout")
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 401)

        bad_login = self.client.post("/api/admin/auth/login", json={"password": "wrong"})
        self.assertEqual(bad_login.status_code, 401)

        good_login = self.client.post(
            "/api/admin/auth/login", json={"password": "secret-password-123"}
        )
        self.assertEqual(good_login.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)

        # Telegram /panel magic link authenticates cleanly
        self.client.post("/api/admin/auth/logout")
        self.post_update(msg_update(self.settings.owner_id, "/panel", first_name="Owner"))
        panel_msg = self.tg.sent_messages[-1]
        url_btn = panel_msg["reply_markup"]["inline_keyboard"][0][0]["url"]
        token = parse_qs(urlparse(url_btn).query)["token"][0]

        magic_resp = self.client.get(f"/admin?token={token}", follow_redirects=False)
        self.assertEqual(magic_resp.status_code, 302)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 200)

    def test_web_admin_dynamic_config_controls_bot_behavior(self) -> None:
        self._authenticate_dashboard()

        # Customize branding, coin name, bonus, video tiers, and force-join channel
        upd = self.client.put(
            "/api/admin/settings",
            json={
                "bot_name": "Client Pro Academy",
                "coin_name": "GEM",
                "currency_symbol": "$",
                "coin_to_inr_rate": 0.5,
                "bonus": 42,
                "ref_bonus": 7,
                "min_withdraw": 50,
                "welcome_message": "Hi {first_name}, welcome to {bot_name}! Earn {coin_name}.",
                "required_channel": "@clientchannel",
                "video_links": [
                    {"title": "VIP Lesson 1", "link": "https://t.me/vip/1", "required": 1}
                ],
            },
        )
        self.assertEqual(upd.status_code, 200)

        # Non-member blocked by force-join channel
        self.tg.chat_members[("@clientchannel", 900)] = "left"
        self.post_update(msg_update(900, "/start", first_name="Zoe"))
        self.assertIn("Please join", self.tg.sent_messages[-1]["text"])

        # Once joined, welcome message and dynamic coin name take effect
        self.tg.chat_members[("@clientchannel", 900)] = "member"
        self.post_update(msg_update(900, "/start", first_name="Zoe"))
        self.assertIn("welcome to Client Pro Academy! Earn GEM.", self.tg.sent_messages[-1]["text"])

        self.post_update(msg_update(900, "/bonus"))
        self.assertIn("42", self.tg.sent_messages[-1]["text"])
        self.assertIn("GEM", self.tg.sent_messages[-1]["text"])

        # Maintenance mode blocks regular users but allows admins
        self.client.put(
            "/api/admin/settings",
            json={"maintenance_mode": True, "maintenance_message": "Upgrading servers"},
        )
        self.post_update(msg_update(900, "/balance"))
        self.assertEqual(self.tg.sent_messages[-1]["text"], "Upgrading servers")

        self.post_update(msg_update(self.settings.owner_id, "/balance", first_name="Owner"))
        self.assertIn("GEM Coin Balance", self.tg.sent_messages[-1]["text"])

    def test_web_admin_users_withdrawals_and_broadcast(self) -> None:
        self._authenticate_dashboard()
        self.post_update(msg_update(950, "/start", first_name="Buyer", username="buyer950"))

        # Adjust balance & send DM via dashboard API
        bal_res = self.client.post(
            "/api/admin/users/950/balance",
            json={"mode": "set", "amount": 150, "notify": True},
        )
        self.assertEqual(bal_res.status_code, 200)
        self.assertEqual(bal_res.json()["balance"], 150.0)

        dm_res = self.client.post(
            "/api/admin/users/950/message",
            json={"text": "Welcome VIP!"},
        )
        self.assertEqual(dm_res.status_code, 200)
        self.assertTrue(any("Welcome VIP!" in m["text"] for m in self.tg.sent_messages))

        # Search users
        users_res = self.client.get("/api/admin/users?search=buyer950")
        self.assertEqual(users_res.status_code, 200)
        self.assertEqual(users_res.json()["total"], 1)

        # User sets wallet & withdraws, then admin declines from dashboard API
        self.post_update(cb_update(950, "/wallet"))
        self.post_update(msg_update(950, "buyer@upi"))
        self.post_update(msg_update(950, "/withdraw"))

        w_list = self.client.get("/api/admin/withdrawals?status=pending").json()["withdrawals"]
        self.assertEqual(len(w_list), 1)
        wid = w_list[0]["wid"]

        dec_res = self.client.post(f"/api/admin/withdrawals/{wid}/decline")
        self.assertEqual(dec_res.status_code, 200)
        self.assertEqual(self.db.get_user(950)["balance"], 150.0)

        # Dashboard broadcast & sync webhook
        self.tg.sent_messages.clear()
        bc_res = self.client.post("/api/admin/broadcast", json={"text": "System announcement"})
        self.assertEqual(bc_res.status_code, 200)
        self.assertEqual(bc_res.json()["sent"], 1)

        wh_res = self.client.post("/api/admin/webhook/sync")
        self.assertEqual(wh_res.status_code, 200)
        self.assertTrue(wh_res.json()["ok"])

    def test_vercel_rewrite_middleware_restores_path_and_query(self) -> None:
        from api.index import app as vercel_app

        wrapped_client = TestClient(vercel_app)
        res_root = wrapped_client.get("/api/index.py?__path=/")
        self.assertEqual(res_root.status_code, 200)
        self.assertEqual(res_root.json()["status"], "ok")

        res_health = wrapped_client.get("/api/index.py?__path=/api/health")
        self.assertEqual(res_health.status_code, 200)
        self.assertEqual(res_health.json()["database"], "connected")

        res_admin = wrapped_client.get("/api/index.py?__path=/admin")
        self.assertEqual(res_admin.status_code, 200)
        self.assertIn("Admin Panel", res_admin.text)

        res_status = wrapped_client.get("/api/index.py?__path=/api/admin/auth/status")
        self.assertEqual(res_status.status_code, 200)
        self.assertIn("authenticated", res_status.json())


if __name__ == "__main__":
    unittest.main()
