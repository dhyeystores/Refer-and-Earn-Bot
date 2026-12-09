"""Async Telegram Bot API client built on httpx for serverless webhooks."""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)


class TelegramClient:
    """Lightweight async wrapper for the Telegram Bot HTTP API."""

    def __init__(self, token: str, client: httpx.AsyncClient | None = None) -> None:
        self.token = token
        self.base_url = f"https://api.telegram.org/bot{token}"
        self._external_client = client

    async def _post(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        clean_payload = {k: v for k, v in payload.items() if v is not None}
        if not self.token:
            return {"ok": False, "description": "BOT_TOKEN is not configured."}

        if self._external_client is not None:
            resp = await self._external_client.post(
                f"{self.base_url}/{method}", json=clean_payload
            )
            data = resp.json()
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.base_url}/{method}", json=clean_payload
                )
                data = resp.json()

        if not data.get("ok"):
            logger.warning("Telegram API %s failed: %s", method, data.get("description"))
        return data

    async def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str | None = None,
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool | None = None,
        protect_content: bool | None = None,
        reply_to_message_id: int | None = None,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        """Send a text message to a Telegram chat or forum topic."""
        return await self._post(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
                "disable_web_page_preview": disable_web_page_preview,
                "protect_content": protect_content,
                "reply_to_message_id": reply_to_message_id,
                "message_thread_id": message_thread_id,
            },
        )

    async def edit_message_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        *,
        parse_mode: str | None = None,
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool | None = None,
    ) -> dict[str, Any]:
        """Edit an existing message text and inline keyboard."""
        return await self._post(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "parse_mode": parse_mode,
                "reply_markup": reply_markup,
                "disable_web_page_preview": disable_web_page_preview,
            },
        )

    async def copy_message(
        self,
        chat_id: int | str,
        from_chat_id: int | str,
        message_id: int,
        *,
        reply_markup: dict[str, Any] | None = None,
        message_thread_id: int | None = None,
    ) -> dict[str, Any]:
        """Copy any message (text or media) without a forward header."""
        return await self._post(
            "copyMessage",
            {
                "chat_id": chat_id,
                "from_chat_id": from_chat_id,
                "message_id": message_id,
                "reply_markup": reply_markup,
                "message_thread_id": message_thread_id,
            },
        )

    async def delete_message(self, chat_id: int | str, message_id: int) -> dict[str, Any]:
        """Delete a message from a chat."""
        return await self._post(
            "deleteMessage", {"chat_id": chat_id, "message_id": message_id}
        )

    async def send_sticker(self, chat_id: int | str, sticker: str) -> dict[str, Any]:
        """Send a sticker by file_id."""
        return await self._post(
            "sendSticker", {"chat_id": chat_id, "sticker": sticker}
        )

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
        show_alert: bool = False,
    ) -> dict[str, Any]:
        """Acknowledge an inline keyboard callback query."""
        return await self._post(
            "answerCallbackQuery",
            {
                "callback_query_id": callback_query_id,
                "text": text,
                "show_alert": show_alert,
            },
        )

    async def get_me(self) -> dict[str, Any]:
        """Retrieve basic bot metadata including username."""
        return await self._post("getMe", {})

    async def get_user_profile_photos(
        self, user_id: int, limit: int = 1
    ) -> dict[str, Any]:
        """Retrieve profile photos count/metadata for an account."""
        return await self._post(
            "getUserProfilePhotos", {"user_id": user_id, "limit": limit}
        )

    async def get_chat_member(
        self, chat_id: int | str, user_id: int
    ) -> dict[str, Any]:
        """Check membership status of a user in a channel or group."""
        return await self._post(
            "getChatMember", {"chat_id": chat_id, "user_id": user_id}
        )

    async def get_chat(self, chat_id: int | str) -> dict[str, Any]:
        """Fetch metadata and existing invite_link for a channel or group."""
        return await self._post("getChat", {"chat_id": chat_id})

    async def create_chat_invite_link(
        self, chat_id: int | str, *, name: str | None = None
    ) -> dict[str, Any]:
        """Generate an invite link for a private channel or group."""
        return await self._post(
            "createChatInviteLink", {"chat_id": chat_id, "name": name}
        )

    async def set_webhook(
        self,
        url: str,
        *,
        secret_token: str | None = None,
        drop_pending_updates: bool = False,
    ) -> dict[str, Any]:
        """Register the HTTPS webhook URL with Telegram."""
        return await self._post(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token or None,
                "drop_pending_updates": drop_pending_updates,
            },
        )

    async def get_webhook_info(self) -> dict[str, Any]:
        """Inspect current Telegram webhook status."""
        return await self._post("getWebhookInfo", {})

    async def delete_webhook(self, drop_pending_updates: bool = False) -> dict[str, Any]:
        """Remove the configured Telegram webhook."""
        return await self._post(
            "deleteWebhook", {"drop_pending_updates": drop_pending_updates}
        )

    async def set_my_commands(
        self,
        commands: list[dict[str, str]],
        scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Register the bot's slash command menu with Telegram."""
        return await self._post(
            "setMyCommands",
            {"commands": commands, "scope": scope},
        )

    async def get_my_commands(
        self, scope: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fetch currently registered Telegram bot commands."""
        return await self._post("getMyCommands", {"scope": scope})
