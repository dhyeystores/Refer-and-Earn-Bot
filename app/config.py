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

DEFAULT_WELCOME_MESSAGE = (
    "👋 <b>Hi {first_name}!</b>\n\n"
    "Welcome to <b>{bot_name}</b>.\n\n"
    "🪙 Points: <b>{balance} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
    "🎁 Invite Reward: <b>{per_refer} {coin_name}</b> per referral\n\n"
    "Choose an option below:"
)

DEFAULT_BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "start", "description": "Open main menu"},
    {"command": "profile", "description": "View balance, points & wallet"},
    {"command": "bonus", "description": "Claim periodic bonus & streak"},
    {"command": "referral", "description": "Get invite link & earnings"},
    {"command": "top", "description": "View top referrers leaderboard"},
    {"command": "tasks", "description": "Complete tasks for bonus points"},
    {"command": "redeem", "description": "Redeem a promo gift code"},
    {"command": "withdraw", "description": "Withdraw points"},
    {"command": "setwallet", "description": "Set payout wallet"},
    {"command": "support", "description": "Contact admin & FAQs"},
    {"command": "statistics", "description": "View bot statistics"},
    {"command": "help", "description": "Show available commands"},
]

DEFAULT_FAQS: list[dict[str, str]] = [
    {
        "question": "How do I earn points?",
        "answer": "Invite friends using your link to earn <b>{per_refer} {coin_name}</b> each, and claim your bonus every {bonus_interval}h.",
    },
    {
        "question": "How do withdrawals work?",
        "answer": "Set your {wallet_type} in Balance, then tap Withdraw once you have at least <b>{min_withdraw} {coin_name}</b>.",
    },
    {
        "question": "Need help with a payout?",
        "answer": "Send a message right here in Support and an admin will reply to you directly.",
    },
]

DEFAULT_COMMAND_TEXTS: dict[str, str] = {
    # Clean button labels
    "btn_profile": "💰 Balance",
    "btn_bonus": "🎁 Bonus",
    "btn_referral": "🔗 Invite",
    "btn_withdraw": "💸 Withdraw",
    "btn_support": "💬 Support",
    "btn_statistics": "📊 Stats",
    "btn_leaderboard": "🏆 Leaderboard",
    "btn_tasks": "📋 Tasks",
    "btn_redeem": "🎟 Redeem",
    "btn_admin_panel": "🛠 Admin",
    # Membership & Menu
    "txt_start_join_channels": (
        "👋 <b>Hi {first_name}!</b>\n\n"
        "Please join the required channel(s) below, then tap <b>✅ Check</b> to continue."
    ),
    "txt_menu_welcome": (
        "<b>{bot_name}</b>\n\n"
        "🪙 Points: <b>{balance} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
        "👥 Referrals: <b>{referral_count}</b>"
    ),
    "txt_help": (
        "<b>{bot_name} Commands</b>\n\n"
        "/start — Main menu\n"
        "/profile — Points &amp; wallet\n"
        "/bonus — Claim {bonus} {coin_name}\n"
        "/referral — Your invite link\n"
        "/setwallet — Save {wallet_type}\n"
        "/withdraw — Request payout\n"
        "/support — Message admin"
    ),
    # Profile & History
    "txt_profile": (
        "<b>Your Balance</b>\n\n"
        "🪙 Available: <b>{balance} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
        "{locked_balance_line}"
        "👥 Invited: <b>{referral_count}</b> ({referral_earned} {coin_name} earned)\n"
        "💳 {wallet_type}: <code>{wallet}</code>"
    ),
    "txt_history": "<b>Recent Activity</b>\n\n{history}",
    "txt_history_empty": "No recent activity yet.",
    # Bonus
    "txt_welcome_bonus": "🎁 <b>Welcome Bonus:</b> You received <b>+{welcome_bonus} {coin_name}</b>!",
    "txt_bonus_claimed": (
        "🎁 <b>+{bonus} {coin_name} added!</b>\n\n"
        "Balance: <b>{balance} {coin_name}</b>"
    ),
    "txt_bonus_cooldown": (
        "⏳ Bonus already claimed.\n\n"
        "Available again in <b>{wait_hours}h {wait_minutes}m {wait_seconds}s</b>."
    ),
    "txt_bonus_disabled": "Bonus is currently turned off.",
    # Referral
    "txt_referral": (
        "🔗 <b>Invite &amp; Earn</b>\n\n"
        "Earn <b>{per_refer} {coin_name}</b> for every friend who joins.\n\n"
        "👥 Invited: <b>{referral_count}</b>\n"
        "💰 Earned: <b>{referral_earned} {coin_name}</b>\n\n"
        "<code>{ref_link}</code>"
    ),
    "txt_referral_list": "<b>Recent Invites</b>\n\n{referral_list}",
    "txt_referral_list_empty": "No referrals yet.",
    "txt_referral_self": "You cannot use your own referral link.",
    "txt_referral_already": "Your account is already registered.",
    "txt_referral_pending_join": (
        "👋 {referred_link} joined via your link. "
        "You'll receive <b>{per_refer} {coin_name}</b> once they complete verification."
    ),
    "txt_referral_earned": (
        "🎉 <b>+{per_refer} {coin_name}</b> from {referred_link}!"
    ),
    "txt_referral_missed_fsub": (
        "⚠️ A user joined via your link, but you missed the <b>{per_refer} {coin_name}</b> reward because you haven't joined all required channels."
    ),
    # Wallet & Withdrawals
    "txt_set_wallet_prompt": (
        "💳 Send your <b>{wallet_type}</b> below (or /cancel):"
    ),
    "txt_set_wallet_saved": "✅ Saved {wallet_type}: <code>{wallet}</code>",
    "txt_withdraw_disabled": "Withdrawals are currently paused.",
    "txt_withdraw_no_balance": "You have no points available to withdraw yet.",
    "txt_withdraw_no_wallet": "Please set your {wallet_type} before withdrawing.",
    "txt_withdraw_amount_prompt": (
        "💸 <b>Withdraw {coin_name}</b>\n\n"
        "Available: <b>{balance} {coin_name}</b>\n"
        "Limits: {min_withdraw} – {max_withdraw} {coin_name}\n\n"
        "Enter the amount to withdraw (or /cancel):"
    ),
    "txt_withdraw_invalid_amount": "Please enter a valid positive number.",
    "txt_withdraw_insufficient": (
        "Not enough points. Available: <b>{balance} {coin_name}</b>"
    ),
    "txt_withdraw_below_min": "Minimum withdrawal is <b>{min_withdraw} {coin_name}</b>.",
    "txt_withdraw_above_max": "Maximum withdrawal is <b>{max_withdraw} {coin_name}</b>.",
    "txt_withdraw_confirm": (
        "<b>Confirm Withdrawal</b>\n\n"
        "Amount: <b>{amount} {coin_name}</b> ({currency_symbol}{fiat_value})\n"
        "{wallet_type}: <code>{wallet}</code>"
    ),
    "txt_withdraw_submitted": (
        "✅ <b>Request submitted</b> (<code>{wid}</code>)\n\n"
        "{amount} {coin_name} is reserved until reviewed."
    ),
    "txt_withdraw_cancelled": "Withdrawal cancelled.",
    "txt_withdraw_approved_user": (
        "✅ <b>Withdrawal Approved</b>\n\n"
        "{amount} {coin_name} ({currency_symbol}{fiat_value}) sent to <code>{wallet}</code>."
    ),
    "txt_withdraw_rejected_user": (
        "❌ <b>Withdrawal Declined</b>\n\n"
        "{amount} {coin_name} has been returned to your balance."
    ),
    # Support & Stats
    "txt_support_prompt": (
        "💬 <b>Support</b>\n\nSend your question or issue below and we'll reply shortly (or /cancel):"
    ),
    "txt_support_sent": "✅ Sent to support. We'll get back to you soon.",
    "txt_statistics": (
        "📊 <b>{bot_name} Stats</b>\n\n"
        "👥 Users: <b>{total_users}</b>\n"
        "💸 Total Paid: <b>{total_withdrawn} {coin_name}</b>\n"
        "🔗 Referrals: <b>{total_referrals}</b>"
    ),
    # General
    "txt_banned": "⛔ Your account is suspended.",
    "txt_cancelled": "Cancelled.",
    # Anti-fake verification
    "txt_verify_captcha": (
        "🔐 <b>Human Verification</b>\n\n"
        "Enter this code to continue: <code>{captcha_code}</code>"
    ),
    "txt_verify_captcha_wrong": (
        "❌ Incorrect code. Please enter: <code>{captcha_code}</code>"
    ),
    "txt_verify_phone": (
        "📱 <b>Phone Verification</b>\n\n"
        "Tap the <b>Share Phone Number</b> button below to verify your account."
    ),
    "txt_verify_phone_invalid": (
        "⚠️ Please tap the <b>Share Phone Number</b> button and share your own contact."
    ),
    "txt_verify_phone_duplicate": (
        "⛔ This phone number is already registered with another account."
    ),
    "txt_verify_phone_country": (
        "⛔ Phone numbers from your region are not eligible."
    ),
    "txt_verify_ip": (
        "🌐 <b>Connection Verification</b>\n\n"
        "Tap <b>Verify Connection</b> below, then return here and tap <b>✅ Check</b>."
    ),
    "txt_verify_ip_pending": "⏳ Verification not completed yet. Tap Verify Connection first.",
    "txt_verify_ip_duplicate_blocked": (
        "⛔ <b>Account Blocked</b>\n\n"
        "A duplicate IP address was detected on your account. Multi-accounting is not allowed."
    ),
    "txt_verify_passed": "✅ Verification complete!",
    "txt_verify_profile_blocked": (
        "⛔ <b>Access Denied — Profile Requirements Not Met</b>\n\n"
        "To use <b>{bot_name}</b>, your Telegram account must have:\n"
        "{profile_checks}\n\n"
        "Update your Telegram profile and tap <b>✅ Check Again</b>."
    ),
    # Engagement, Promo, Tasks, Wallet Safety & Anti-Fraud
    "txt_leaderboard": (
        "🏆 <b>Top Referrers Leaderboard</b>\n\n"
        "{leaderboard_rows}\n\n"
        "Invite friends with /referral to climb the ranks!"
    ),
    "txt_leaderboard_empty": "No referrals recorded yet. Be the first on the leaderboard!",
    "txt_redeem_prompt": "🎟 Send your <b>Promo / Gift Code</b> below (or /cancel):",
    "txt_redeem_success": (
        "🎉 <b>Promo Code Redeemed!</b>\n\n"
        "Code: <code>{promo_code}</code>\n"
        "Reward: <b>+{amount} {coin_name}</b>\n"
        "Balance: <b>{balance} {coin_name}</b>"
    ),
    "txt_redeem_invalid": "❌ Invalid, expired, fully claimed, or already used promo code.",
    "txt_redeem_not_allowed": "⛔ This promo code is reserved for another user.",
    "txt_tasks_list": (
        "📋 <b>Available Tasks &amp; Offers</b>\n\n"
        "Complete tasks below to earn extra <b>{coin_name}</b>:"
    ),
    "txt_tasks_empty": "📭 No tasks are available right now. Check back later!",
    "txt_task_claimed": "✅ Task completed! You earned <b>+{amount} {coin_name}</b>.",
    "txt_wallet_duplicate": "⛔ This {wallet_type} is already linked to another account.",
    "txt_wallet_locked": "🔒 You cannot change your {wallet_type} while a withdrawal request is pending.",
    "txt_withdraw_pending_exists": "⏳ You already have a pending withdrawal request. Wait for review before creating another.",
    "txt_rate_limited": "⏳ Slow down! Please wait a few seconds before sending another request.",
    "txt_clawback_notice": (
        "⚠️ <b>Referral Audit Adjustment</b>\n\n"
        "<b>{clawback_count}</b> referral(s) left the required channels or were removed, "
        "so <b>{amount} {coin_name}</b> was deducted."
    ),
}

DEFAULT_BOT_CONFIG: dict[str, object] = {
    "bot_name": "Refer & Earn Bot",
    "bot_username": "",
    "coin_name": "PTS",
    "currency_symbol": "₹",
    "coin_to_inr_rate": 1.0,
    "wallet_type": "UPI ID",
    "welcome_bonus_enabled": True,
    "welcome_bonus": 5.0,
    "bonus": 10.0,
    "bonus_cooldown_hours": 24.0,
    "ref_bonus": 5.0,
    "referral_require_referred_fsub": True,
    "referral_require_referrer_fsub": False,
    "referral_clawback_enabled": False,
    "streak_bonus_enabled": True,
    "streak_bonus_step": 2.0,
    "streak_max_days": 7,
    "leaderboard_enabled": True,
    "promo_codes_enabled": True,
    "tasks_enabled": True,
    "tasks": [],
    "min_withdraw": 50.0,
    "max_withdraw": 5000.0,
    "wallet_block_duplicates": True,
    "wallet_lock_on_pending_withdraw": True,
    "allow_multiple_pending_withdrawals": False,
    "rate_limit_max_per_minute": 30,
    "rate_limit_cooldown_seconds": 0.0,
    "daily_bonus_enabled": True,
    "withdrawals_enabled": True,
    "video_rewards_enabled": False,
    "video_delete_seconds": 5,
    "protect_video_content": True,
    "video_links": DEFAULT_VIDEO_LINKS,
    "membership_channels": [],
    "force_sub_enabled": True,
    "required_channel": "",
    "private_log_channel": "",
    "public_log_channel": "",
    "log_chat_id": "",
    "log_topic_id": "",
    "do_log_bonus": False,
    "welcome_message": DEFAULT_WELCOME_MESSAGE,
    "menu_message": "Invite friends using your referral link to earn rewards!",
    "share_text": "Join and earn rewards!",
    "powered_by_text": "Dhyey Stores",
    "powered_by_url": "https://t.me/dhyeygotyou",
    "maintenance_mode": False,
    "maintenance_message": "🛠️ Bot is currently under maintenance. Please check back later!",
    "notify_owner_new_user": True,
    "notify_owner_withdrawal": True,
    "texts": DEFAULT_COMMAND_TEXTS,
    "faqs": DEFAULT_FAQS,
    "bot_commands": DEFAULT_BOT_COMMANDS,
    "auto_sync_commands": True,
    "verify_captcha_enabled": False,
    "verify_phone_enabled": False,
    "verify_phone_block_duplicates": True,
    "verify_phone_allowed_prefixes": "",
    "verify_phone_blocked_prefixes": "",
    "verify_ip_enabled": False,
    "verify_ip_block_duplicates": True,
    "verify_ip_block_vpn": True,
    "verify_device_fingerprint_enabled": True,
    "verify_ip_allowed_countries": "",
    "verify_avatar_enabled": True,
    "verify_username_enabled": True,
    "verify_nickname_enabled": True,
    "verify_nickname_min_length": 2,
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
