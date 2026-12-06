"""CLI utility to register or inspect the Telegram webhook URL."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_settings
from app.telegram import TelegramClient


async def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Telegram bot webhook.")
    parser.add_argument(
        "--url",
        help="Public HTTPS base or webhook URL (e.g. https://my-app.vercel.app/api/webhook)",
    )
    parser.add_argument(
        "--info",
        action="store_true",
        help="Print current Telegram webhook info.",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete the current webhook.",
    )
    parser.add_argument(
        "--drop-pending",
        action="store_true",
        help="Drop pending updates when setting or deleting webhook.",
    )
    args = parser.parse_args()

    settings = get_settings()
    if not settings.bot_token:
        print("Error: BOT_TOKEN is not set in environment / .env", file=sys.stderr)
        sys.exit(1)

    tg = TelegramClient(settings.bot_token)

    if args.info:
        print(await tg.get_webhook_info())
        return

    if args.delete:
        print(await tg.delete_webhook(drop_pending_updates=args.drop_pending))
        return

    if not args.url:
        parser.error("Provide --url, --info, or --delete.")

    webhook_url = args.url.rstrip("/")
    if not webhook_url.endswith("/api/webhook") and not webhook_url.endswith("/webhook"):
        webhook_url = f"{webhook_url}/api/webhook"

    res = await tg.set_webhook(
        webhook_url,
        secret_token=settings.webhook_secret or None,
        drop_pending_updates=args.drop_pending,
    )
    print(res)


if __name__ == "__main__":
    asyncio.run(main())
