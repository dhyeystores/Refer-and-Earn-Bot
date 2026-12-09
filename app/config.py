"""Minimal environment configuration; all business settings and texts live in MongoDB Atlas."""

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
    "🎉 <b>Hey {first_name}, Welcome to {bot_name}!</b>\n\n"
    "Refer friends, claim daily bonuses, and withdraw your {coin_name} Points directly to your {wallet_type}."
)

DEFAULT_FAQS: list[dict[str, str]] = [
    {
        "question": "How does the referral program work?",
        "answer": "You get a unique referral link from the bot. Share this link with your friends. When they join and complete the required tasks, you earn {coin_name} Points.",
    },
    {
        "question": "Where can I find my referral link?",
        "answer": "Click the <b>Referral</b> button in the menu or send /referral.",
    },
    {
        "question": "How many people can I refer?",
        "answer": "There is <b>no limit!</b> The more people you refer, the more {coin_name} you earn.",
    },
    {
        "question": "How can I get a free bonus?",
        "answer": "Click the <b>Bonus</b> button or send /bonus every {bonus_interval} hour(s) to claim free {coin_name}.",
    },
    {
        "question": "Can I withdraw my earnings?",
        "answer": "Yes! Once your balance reaches <b>{min_withdraw} {coin_name}</b>, set your {wallet_type} and tap <b>Withdraw</b>.",
    },
    {
        "question": "How do I contact support?",
        "answer": "Click <b>Support</b> in the menu or send /support to message the admin directly.",
    },
]

DEFAULT_COMMAND_TEXTS: dict[str, str] = {
    # Reply keyboard button labels
    "btn_profile": "👤 Profile",
    "btn_bonus": "🎁 Bonus",
    "btn_referral": "👫 Referral",
    "btn_withdraw": "📤 Withdraw",
    "btn_support": "📞 Support",
    "btn_statistics": "📊 Statistics",
    "btn_admin_panel": "⚙️ Admin Panel",
    # Membership & Menu
    "txt_start_join_channels": (
        "🎉 <b>Hey {first_name}, Welcome to {bot_name}!</b>\n\n"
        "⚠️ To get started, join all the channels below.\n\n"
        "Once you've joined them all, tap <b>✅ Joined</b> to continue! 🚀"
    ),
    "txt_menu_welcome": "🎉 <b>Welcome to {bot_name} Menu!</b>\n\nChoose an option below:",
    "txt_help": (
        "🤖 <b>{bot_name} Commands</b>\n\n"
        "/start - Open main menu\n"
        "/profile - View your {coin_name} points &amp; wallet\n"
        "/bonus - Claim {bonus} {coin_name} every {bonus_interval}h\n"
        "/referral - Your referral link &amp; earnings\n"
        "/setwallet - Set your {wallet_type}\n"
        "/withdraw - Withdraw {coin_name} to {wallet_type}\n"
        "/support - Contact admin &amp; FAQs\n"
        "/statistics - View bot statistics"
    ),
    # Profile & History
    "txt_profile": (
        "👤 <b>User:</b> <a href=\"tg://user?id={user_id}\">{full_name}</a>\n"
        "🆔 <b>ID:</b> <code>{user_id}</code>\n\n"
        "🪙 <b>Points / Balance:</b> <code>{balance} {coin_name}</code> ({currency_symbol}{fiat_value})\n"
        "{locked_balance_line}"
        "👥 <b>Referrals:</b> {referral_count} (Earned: {referral_earned} {coin_name})\n"
        "💳 <b>{wallet_type}:</b> <code>{wallet}</code>"
    ),
    "txt_history": "📃 <b>Transaction History [Recent 10]:</b>\n\n{history}",
    "txt_history_empty": "History is Empty",
    # Bonus
    "txt_bonus_claimed": (
        "🎁 <b>Congrats, You Received {bonus} {coin_name}!</b>\n\n"
        "💰 Current Balance: <b>{balance} {coin_name}</b>\n"
        "🔎 Check Back After {bonus_interval} Hour(s)"
    ),
    "txt_bonus_cooldown": (
        "📛 <b>You Already Received Bonus In Last {bonus_interval} Hour(s)</b>\n\n"
        "⏳ Come Back After: <b>{wait_hours}h {wait_minutes}m {wait_seconds}s</b>"
    ),
    "txt_bonus_disabled": "⛔ Bonus is currently disabled by admin.",
    # Referral
    "txt_referral": (
        "👥 <b>Total Referrals:</b> {referral_count}\n\n"
        "🎁 <b>Per Referral:</b> {per_refer} {coin_name}\n\n"
        "💰 <b>Total Earned:</b> {referral_earned} {coin_name}\n\n"
        "🚀 <b>Your Referral Link:</b>\n<code>{ref_link}</code>"
    ),
    "txt_referral_list": "📄 <b>Referral List [Recent 10]:</b>\n\n{referral_list}",
    "txt_referral_list_empty": "Referral List is Empty",
    "txt_referral_self": "❌ You just clicked on your own refer link!",
    "txt_referral_already": "❌ You’ve already been referred!",
    "txt_referral_pending_join": (
        "🆕 New user on your referral link: {referred_link}\n\n"
        "🎉 You'll receive <b>{per_refer} {coin_name}</b> once the user joins all channels!"
    ),
    "txt_referral_earned": (
        "✅ <b>You Earned: {per_refer} {coin_name}</b>\n\n"
        "<i>Successful Referral:</i> {referred_link}"
    ),
    # Wallet & Withdrawals
    "txt_set_wallet_prompt": (
        "💳 <b>Enter Your {wallet_type}</b>\n\n"
        "<i>Make sure it's accurate — payouts will be sent here.</i>\n\n"
        "To Cancel: /cancel"
    ),
    "txt_set_wallet_saved": "✅ Your {wallet_type} has been set to: <code>{wallet}</code>",
    "txt_withdraw_disabled": "⛔ Withdrawals are currently disabled by admin.",
    "txt_withdraw_no_balance": "❌ Insufficient balance to withdraw!",
    "txt_withdraw_no_wallet": (
        "❌ <b>{wallet_type} not set!</b>\n\n"
        "➡️ Please add your {wallet_type} to request a withdrawal."
    ),
    "txt_withdraw_amount_prompt": (
        "📤 <b>Enter Amount To Withdraw</b>\n\n"
        "💰 Available: <code>{balance} {coin_name}</code>\n"
        "📉 Min: <b>{min_withdraw} {coin_name}</b> | 📈 Max: <b>{max_withdraw} {coin_name}</b>\n\n"
        "To Cancel: /cancel"
    ),
    "txt_withdraw_invalid_amount": "❌ Invalid Withdraw Amount! Please enter a positive number.",
    "txt_withdraw_insufficient": (
        "❌ <b>Insufficient balance to withdraw!</b>\n\n"
        "💰 Available Balance: <b>{balance} {coin_name}</b>"
    ),
    "txt_withdraw_below_min": "❌ Minimum withdrawal amount: <b>{min_withdraw} {coin_name}</b>",
    "txt_withdraw_above_max": "❌ Maximum withdrawal amount: <b>{max_withdraw} {coin_name}</b>",
    "txt_withdraw_confirm": (
        "📤 <b>Withdrawal Confirmation:</b>\n\n"
        "💰 Withdrawal Amount: <b>{amount} {coin_name}</b> ({currency_symbol}{fiat_value})\n\n"
        "💳 {wallet_type}: <code>{wallet}</code>"
    ),
    "txt_withdraw_submitted": (
        "☑️ <b>Withdrawal Request Sent To Admin!</b>\n\n"
        "🔐 Added in Locked Balance: <b>{amount} {coin_name}</b>\n"
        "🆔 Request ID: <code>{wid}</code>\n\n"
        "⏳ Wait for approval by Admin."
    ),
    "txt_withdraw_cancelled": "❌ Withdrawal Request Cancelled!",
    "txt_withdraw_approved_user": (
        "☑️ <b>Your Withdrawal Request Accepted!</b>\n\n"
        "💰 Amount: <b>{amount} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
        "➡️ Sent to {wallet_type}: <code>{wallet}</code>"
    ),
    "txt_withdraw_rejected_user": (
        "❌ <b>Your Withdrawal Request Rejected!</b>\n\n"
        "💰 Amount: <b>{amount} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
        "➡️ Amount returned to your balance."
    ),
    # Support & Stats
    "txt_support_prompt": (
        "📞 <b>Enter Your Support Message For Admin</b>\n\n"
        "➡️ Any text or media message is accepted\n\n"
        "To Cancel: /cancel"
    ),
    "txt_support_sent": "✅ Message Has Been Sent To Admin!",
    "txt_statistics": (
        "📊 <b>Statistics of @{bot_username}</b>\n\n"
        "👥 Total Users: <b>{total_users}</b>\n\n"
        "📤 Total Withdrawal: <b>{total_withdrawn} {coin_name}</b>\n\n"
        "👫 Total Successful Referrals: <b>{total_referrals}</b>"
    ),
    # General
    "txt_banned": "⛔ You are banned from using this bot.",
    "txt_cancelled": "❌ Process Has Been Cancelled!",
}

DEFAULT_BOT_CONFIG: dict[str, object] = {
    "bot_name": "Refer & Earn Bot",
    "bot_username": "",
    "coin_name": "PTS",
    "currency_symbol": "₹",
    "coin_to_inr_rate": 1.0,
    "wallet_type": "UPI ID",
    "bonus": 10.0,
    "bonus_cooldown_hours": 24.0,
    "ref_bonus": 5.0,
    "min_withdraw": 50.0,
    "max_withdraw": 5000.0,
    "daily_bonus_enabled": True,
    "withdrawals_enabled": True,
    "video_rewards_enabled": False,
    "video_delete_seconds": 5,
    "protect_video_content": True,
    "video_links": DEFAULT_VIDEO_LINKS,
    "membership_channels": [],
    "required_channel": "",
    "private_log_channel": "",
    "public_log_channel": "",
    "do_log_bonus": False,
    "welcome_message": DEFAULT_WELCOME_MESSAGE,
    "menu_message": "Invite friends using your referral link to earn rewards!",
    "share_text": "Join this Refer & Earn bot and start earning!",
    "powered_by_text": "Dhyey Stores",
    "powered_by_url": "https://t.me/dhyeygotyou",
    "maintenance_mode": False,
    "maintenance_message": "🛠️ Bot is currently under maintenance. Please check back later!",
    "notify_owner_new_user": True,
    "notify_owner_withdrawal": True,
    "notify_owner_errors": True,
    "error_sticker_id": DEFAULT_ERROR_STICKER_ID,
    "texts": DEFAULT_COMMAND_TEXTS,
    "faqs": DEFAULT_FAQS,
    "admin_panel_password_hash": "",
    "session_secret": "",
    "total_requests": 0,
    "total_message_length": 0,
    "total_withdrawn": 0.0,
    "total_referrals_global": 0,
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
