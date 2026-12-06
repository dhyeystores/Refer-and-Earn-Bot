# Refer and Earn Telegram Bot (Python + MongoDB Atlas + Vercel)

A Python conversion of [Refer-and-Earn-Bot](https://github.com/dhyeyppatel/Refer-and-Earn-Bot) built for **freelance client delivery** with **FastAPI**, **MongoDB Atlas (`pymongo`)**, **Telegram Webhooks**, and a built-in **Web Admin Panel** on **Vercel**.

Only **3 environment variables** are required (`BOT_TOKEN`, `MONGODB_URI`, `OWNER_ID`). Everything else—branding, coin name, currency symbol, conversion rate, bonuses, cooldowns, withdrawal limits, video reward tiers, welcome/menu messages, force-join channel, maintenance mode, and admin access—is stored dynamically in **MongoDB Atlas** and editable live from the **Web Admin Panel** (`/admin`).

---

## Features

- **Minimal Environment Config, Maximum Dynamic Control**
  - Configure branding (`bot_name`, `coin_name`, `currency_symbol`, `coin_to_inr_rate`), messages, feature toggles, video tiers, and moderation live from `/admin` without redeploying Vercel.
- **Built-in Web Admin Dashboard (`/admin`)**
  - Stateless HMAC cookie authentication (serverless-safe across Vercel instances)
  - First-time browser setup verified by `OWNER_ID` + `BOT_TOKEN`, or instant 15-minute magic login links via `/panel` inside Telegram
  - Overview analytics, live webhook sync, user search & moderation, balance editor, withdrawal queue (Approve / Decline & Refund), video tier builder, broadcast tool, and maintenance mode
- **Referral & Video Unlock Rewards**
  - Unique per-user referral tracking in MongoDB Atlas (`referrals` unique index prevents duplicate or self-referral abuse)
  - Progressive video reward unlocks (`/menu`, `/checkrefs`, `/getvideo`) with configurable `protect_content` and auto-delete timer
- **Monetary Coin & UPI Wallet System**
  - `/bonus` — configurable daily bonus & cooldown hours
  - `/balance` — live balance with quick withdraw button
  - `/setwallet` / `/wallet` — persistent UPI ID setup
  - `/withdraw` — atomic balance deduction & owner alert with inline Approve/Decline buttons
- **Optional Force-Join Channel & Maintenance Mode**
  - Set `required_channel` (e.g. `@yourchannel`) or toggle `maintenance_mode` directly from the Admin Panel

---

## Project Structure

```text
├── api/
│   └── index.py            # Vercel serverless entrypoint
├── app/
│   ├── auth.py             # PBKDF2 password hashing & HMAC session/magic tokens
│   ├── config.py           # Minimal env config + default DB seed values
│   ├── db.py               # MongoDB Atlas client & atomic repository
│   ├── main.py             # FastAPI webhook & health routes
│   ├── telegram.py         # Async Telegram Bot API client (httpx)
│   ├── web_admin.py        # Web Admin Panel REST API & auth routes
│   ├── web/
│   │   └── dashboard.html  # Single-file responsive Admin Dashboard UI
│   └── handlers/
│       ├── admin.py        # Telegram /admin, /panel & payout commands
│       ├── common.py       # Context, templates, force-join & auth guards
│       ├── router.py       # Update router, state machine & error alerts
│       ├── support.py      # /report, /reply & /stats
│       ├── user.py         # /start, /menu, /checkrefs, /getvideo, /bonus
│       └── wallet.py       # /balance, /setwallet, /wallet, /withdraw
├── scripts/
│   └── set_webhook.py      # CLI helper to register Telegram webhook
├── tests/
│   └── test_bot.py         # Unit & FastAPI integration tests
├── .env.example
├── requirements.txt
└── vercel.json
```

---

## Setup & Deployment

### 1. MongoDB Atlas Setup
1. Create a free cluster in [MongoDB Atlas](https://www.mongodb.com/atlas).
2. Create a database user and allow network access (`0.0.0.0/0` in Network Access for Vercel serverless IPs).
3. Copy your `mongodb+srv://...` connection string.

### 2. Minimal Environment Variables
Copy `.env.example` to `.env` locally, and set the same variables in **Vercel Project Settings -> Environment Variables**:

| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | Yes | Telegram bot token from `@BotFather` |
| `MONGODB_URI` | Yes | MongoDB Atlas `mongodb+srv://...` connection string |
| `OWNER_ID` | Yes | Owner's numeric Telegram user ID |
| `WEBHOOK_SECRET` | Optional | Secret token for `X-Telegram-Bot-Api-Secret-Token` & `/api/setup-webhook` |
| `MONGODB_DB_NAME` | Optional | Database name (defaults to `refer_earn_bot`) |

### 3. Deploy to Vercel
1. Push to GitHub/GitLab/Bitbucket and import into [Vercel](https://vercel.com), **or** run:
   ```bash
   vercel --prod
   ```
2. Verify health check:
   `GET https://<your-app>.vercel.app/api/health` -> `{"status": "healthy", "database": "connected"}`
3. Open the **Web Admin Panel** at `https://<your-app>.vercel.app/admin`:
   - Complete **First-Time Panel Setup** with your `OWNER_ID`, `BOT_TOKEN`, and a dashboard password, then click **Sync Webhook** in the top bar (or run `python scripts/set_webhook.py --url https://<your-app>.vercel.app/api/webhook`).
   - Or send `/admin` -> **Open Web Admin Panel** inside Telegram for a one-click login link.

---

## Local Development & Testing

Run locally:
```bash
uvicorn api.index:app --reload
```

Run tests:
```bash
python -m unittest discover -s tests -v
```
