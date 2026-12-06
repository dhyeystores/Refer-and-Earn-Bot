"""Minimal environment configuration; all business settings live in MongoDB Atlas."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

DEFAULT_VIDEO_LINKS: list[dict[str, object]] = [
    {
        "title": "Reward Video 1",
        "link": "https://t.me/utustoreroombot?start=BQADAQADWgYAAmmt8UfcEnY4CSsslBYE",
        "required": 3,
    },
    {
        "title": "Reward Video 2",
        "link": "https://t.me/utustoreroombot?start=BQADAQADXAYAAmmt8UeZs5bXhyu4HRYE",
        "required": 6,
    },
    {
        "title": "Reward Video 3",
        "link": "https://t.me/utustoreroombot?start=BQADAQADXwYAAmmt8UdwI3qxCdhD0RYE",
        "required": 9,
    },
    {
        "title": "Reward Video 4",
        "link": "https://t.me/utustoreroombot?start=BQADAQADYQYAAmmt8UdHYwqUxhNrgBYE",
        "required": 12,
    },
    {
        "title": "Reward Video 5",
        "link": "https://t.me/utustoreroombot?start=BQADAQADYgYAAmmt8UehfGDGaWdsChYE",
        "required": 15,
    },
]

DEFAULT_ERROR_STICKER_ID = (
    "CAACAgIAAxkBAAMCZnBKHHgDzY6mDNFc2SwTXqlnMj4AAgIBAAJWnb0KTuJsgctA5P81BA"
)

DEFAULT_WELCOME_MESSAGE = (
    "📚 <b>Welcome to {bot_name}!</b>\n\n"
    "Unlock exclusive course content using your referral power.\n\n"
    "Use /menu to get your referral link and start earning rewards."
)

DEFAULT_BOT_CONFIG: dict[str, object] = {
    "bot_name": "SoS Academy",
    "bot_username": "",
    "coin_name": "YEY",
    "currency_symbol": "₹",
    "coin_to_inr_rate": 0.1,
    "bonus": 10.0,
    "bonus_cooldown_hours": 24.0,
    "ref_bonus": 1.0,
    "min_withdraw": 100.0,
    "daily_bonus_enabled": True,
    "withdrawals_enabled": True,
    "video_rewards_enabled": True,
    "video_delete_seconds": 5,
    "protect_video_content": True,
    "video_links": DEFAULT_VIDEO_LINKS,
    "welcome_message": DEFAULT_WELCOME_MESSAGE,
    "menu_message": "Invite friends using your referral link to unlock the video.",
    "share_text": "Check this cool non-monetary refer and earn bot",
    "required_channel": "",
    "powered_by_text": "Dhyey Stores",
    "powered_by_url": "https://t.me/dhyeygotyou",
    "maintenance_mode": False,
    "maintenance_message": "🛠️ Bot is currently under maintenance. Please check back later!",
    "notify_owner_new_user": True,
    "notify_owner_withdrawal": True,
    "notify_owner_errors": True,
    "error_sticker_id": DEFAULT_ERROR_STICKER_ID,
    "admin_panel_password_hash": "",
    "session_secret": "",
    "total_requests": 0,
    "total_message_length": 0,
}


def _parse_int(value: str | None, default: int = 0) -> int:
    if not value:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Minimal environment settings required to boot the service."""

    bot_token: str
    owner_id: int
    mongodb_uri: str
    mongodb_db_name: str
    webhook_secret: str


def get_settings() -> Settings:
    """Build minimal bootstrap settings from environment variables."""
    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        owner_id=_parse_int(os.getenv("OWNER_ID"), 0),
        mongodb_uri=os.getenv("MONGODB_URI", "").strip(),
        mongodb_db_name=os.getenv("MONGODB_DB_NAME", "refer_earn_bot").strip()
        or "refer_earn_bot",
        webhook_secret=os.getenv("WEBHOOK_SECRET", "").strip(),
    )
