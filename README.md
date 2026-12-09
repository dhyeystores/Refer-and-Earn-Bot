# Refer and Earn Telegram Bot (Python + MongoDB Atlas + Vercel)

A production-ready monetary **Refer & Earn Telegram Bot** built with **FastAPI**, **MongoDB Atlas (`pymongo`)**, **Telegram Webhooks**, and a single-file responsive **Web Admin Panel (`/admin`)** designed for **Vercel** serverless deployment. Built & maintained by **[CommonThread](https://t.me/commonthread)**.

Only **3 environment variables** are required (`BOT_TOKEN`, `MONGODB_URI`, `OWNER_ID`). Everything else—branding, points/currency settings, welcome bonus, referral rules, periodic bonus, withdrawal limits, public/private Force-Sub channels & groups, 3-step anti-fake user verification, Telegram slash commands, every bot message & button label, interactive FAQs, admin roles, and maintenance mode—is stored dynamically in **MongoDB Atlas** and editable live from `/admin` without redeploying.

---

## 1. Admin Feature List (Web Panel + Telegram Admin Tools)

### A. Web Admin Panel (`/admin`) & Security
- **Serverless Stateless Authentication**: PBKDF2-SHA256 password hashing with HMAC-SHA256 signed HTTP-only session cookies (safe across stateless Vercel invocations).
- **Two Login Methods**:
  - **First-Time Browser Setup**: Verified using `OWNER_ID` + `BOT_TOKEN` to initialize the dashboard password.
  - **One-Click Telegram Magic Link**: Run `/panel` (or tap **Open Web Admin Panel** in `/admin`) inside Telegram to receive a 15-minute signed login URL.
- **Live Overview & Diagnostics**:
  - Real-time metrics: total users, banned users, admin count, total global referrals, total available points, pending withdrawals, total withdrawn points, total requests, and webhook status.
  - **Test Bot** button (`POST /api/admin/test-bot`) to verify Telegram `getMe` connectivity and bot token validity.
  - **Sync Webhook** button (`POST /api/admin/webhook/sync`) to register the production `/api/webhook` URL (with optional `WEBHOOK_SECRET`) directly from the dashboard.
- **Mobile-Optimized Web Interface**: Phone-friendly layout with a sticky scrollable tab bar, mobile **Sign Out** button in the topbar, 2-column stats grid, single-column stacked forms, touch-friendly buttons, zoom-safe `16px` mobile inputs, and horizontally scrollable tables.

### B. Dynamic Branding, Monetary Economy & Rewards
- **Full Branding Control**: Edit `bot_name`, `bot_username`, `powered_by_text`, and `powered_by_url` live.
- **Dynamic Monetary Currency & Rate**: Configure `coin_name` (e.g., `PTS`, `USD`, `INR`), `currency_symbol` (e.g., `₹`, `$`), `coin_to_inr_rate` (1 point → fiat conversion), and `wallet_type` (e.g., `UPI ID`, `USDT TRC20`, `PayPal Email`).
- **Dynamic Welcome Bonus**: Toggle `welcome_bonus_enabled` and set `welcome_bonus` (awarded once on `/start` before Force-Sub and verification checks).
- **Periodic & Streak Bonus**: Toggle `daily_bonus_enabled`, set `bonus` points, configure `bonus_cooldown_hours`, and award progressive consecutive daily streak bonuses (`streak_bonus_enabled`, `streak_bonus_step`, `streak_max_days`).
- **Engagement Modules**: Toggle Referral Leaderboard (`/top`), Promo / Gift Codes (`/redeem`), and Task / Offer Wall (`/tasks`).
- **Referral & Withdrawal Controls**: Configure `ref_bonus`, `withdrawals_enabled`, `min_withdraw`, `max_withdraw`, duplicate wallet blocking (`wallet_block_duplicates`), wallet lock during pending payout (`wallet_lock_on_pending_withdraw`), and single-pending-withdrawal enforcement (`allow_multiple_pending_withdrawals`).

### C. Force-Sub Channels & Groups (Public & Private)
- **Multi-Chat Support**: Add unlimited required **public channels**, **public groups**, **private channels**, or **private groups** (`membership_channels`).
- **Invite Link Automation**: Paste custom invite links (`https://t.me/+...`) for private chats, or leave blank so the bot calls `createChatInviteLink` automatically when it is an admin.
- **Global & Old-User Enforcement**: Toggle `force_sub_enabled`. Non-admin users (including **pre-existing/old users**) must be joined in all configured chats before using commands, stale prompt states, or free-text interactions.
- **Granular Referral Force-Sub Toggles**:
  - `referral_require_referred_fsub`: Require the referred user to join Force-Sub before referral points credit.
  - `referral_require_referrer_fsub`: Require the **referrer** to also remain joined in all Force-Sub chats at reward time, or withhold points and alert them (`txt_referral_missed_fsub`).
  - `referral_clawback_enabled`: Automatically audit and claw back rewards for banned or unjoined referrals on withdrawal approval (or manually via **Audit Refs**).

### D. Account Profile Gate & 3-Method Anti-Fake User Verification
- **Account Profile Gate (No Entry If Missing)**:
  - **Avatar Check (`verify_avatar_enabled`)**: Uses `getUserProfilePhotos` to verify the user has a profile photo set.
  - **Username Check (`verify_username_enabled`)**: Requires a Telegram `@username` on the account.
  - **Nickname Check (`verify_nickname_enabled`, `verify_nickname_min_length`)**: Ensures a non-empty alphanumeric display name meeting minimum length.
- **Toggle Methods One-at-a-Time or All-at-Once**: Enable any single method, any combination, or all 3 methods at once from the Web Admin Panel presets or Telegram `/admin` -> **🛡️ Verification & Profile Gate**:
  - **1. Captcha Code (`verify_captcha_enabled`)**: Dynamic alphanumeric code with inline refresh before accessing the bot or crediting referrals.
  - **2. Phone Number Verification (`verify_phone_enabled`)**: Authentic Telegram contact share (matching `user_id`), optional duplicate-phone blocking (`verify_phone_block_duplicates`), allowed dial prefixes (`verify_phone_allowed_prefixes`), and disposable/VoIP blocked prefixes (`verify_phone_blocked_prefixes`).
  - **3. Web IP & Browser Fingerprint Verification (`verify_ip_enabled`)**: Signed `/verify-ip?token=...` check with VPN/proxy blocking (`verify_ip_block_vpn`), browser device fingerprint verification (`verify_device_fingerprint_enabled`), immediate auto-ban on duplicate IPs/devices (`verify_ip_block_duplicates`), and allowed country ISO codes (`verify_ip_allowed_countries`).
  - **Non-Blocking Admin IP Tracking**: Admins receive a non-blocking IP check link on `/start` and also have their IP/region recorded when signing into `/admin`, bypassing blocks, bans, and region/VPN restrictions.
- **Flood & Spam Rate Limiting**: Configure `rate_limit_max_per_minute` and `rate_limit_cooldown_seconds` per user.
- **Enforced for Old & New Users**: Existing and new accounts alike are gated if they lack profile requirements, haven't joined Force-Sub, or haven't completed verification.
- **Per-User Verification Reset**: Reset any user's profile, captcha, phone, and IP verification flags via the Web Admin Panel (`POST /api/admin/users/{user_id}/reset-verify`).

### E. Bot Commands, Dynamic Texts & Interactive FAQs
- **Telegram Command Menu Manager (`setMyCommands`)**: Add, edit, reorder, or delete bot slash commands & descriptions from the **Bot Commands** tab, push updates via **Save & Sync to Telegram**, and toggle `auto_sync_commands` on `/start`.
- **Dynamic Messages & Button Labels**: Customize 30+ HTML templates (`welcome_message`, `txt_welcome_bonus`, `txt_profile`, `txt_bonus_claimed`, `txt_referral`, `txt_referral_missed_fsub`, withdrawal prompts, verification prompts, inline button labels, etc.) using 25+ dynamic placeholders (`{first_name}`, `{balance}`, `{welcome_bonus}`, `{fiat_value}`, `{ref_link}`, etc.).
- **Dynamic FAQ Builder**: Add, edit, or remove `/FAQs` entries with dynamic placeholders.

### F. Withdrawals, Users & Moderation
- **Withdrawal Queue & CSV Exports**: Filter `pending`, `approved`, `declined`, or `all` requests; **Approve** runs optional referral clawback, deducts locked balance, and announces to `public_log_channel`, while **Decline** atomically refunds `locked_balance`. Download CSV reports anytime (`GET /api/admin/export/users.csv`, `GET /api/admin/export/withdrawals.csv`).
- **Promo Code & Offer Wall Manager**: Bulk-create `/redeem` promo codes (one code per line, duplicate-safe, once per individual user with no global max-uses cap, optional expiry hours, and optional specific Telegram User ID restriction `allowed_user_id`), toggle/delete codes, and manage `/tasks` (with optional channel/group auto-verification).
- **Combined Channel & Group Manager (`/channels` & Web Panel)**: Bulk-add multiple channel/group links (one per line) with automatic bot membership & admin permission verification, plus one-click **🔍 Check All Channels** to audit all registered chats.
- **User Directory, GeoIP2 Regions & Actions**: Search users by Telegram ID, name, `@username`, wallet, IP address, or resolved region; view live **Users by Region** breakdown (`geoip2` + edge geo headers); filter by `All`, `Admins`, `Banned`, or `Has Wallet`.
- **Per-User Controls**: Adjust points (`+/-`), ban/unban, promote/demote admins, reset verification flags, audit referrals (`Audit Refs`), or send direct messages to any user from `/admin`.
- **Telegram In-Chat Admin Commands**:
  - `/admin` — Reply Keyboard Admin Menu (including **🛡️ Verification Settings** & **📢 Channels & Groups**)
  - `/channels` — Combined channel/group manager (bulk add links, verify bot admin permissions, quick check all)
  - `/panel` — Generate 15-minute Web Admin magic login link
  - `/AddAdmin` & `/RemoveAdmin` — Owner-only admin role management
  - `/ban` & `/unban` — User moderation
  - `/ChangeBal` & `/FindUserBal` — Credit/deduct points and inspect user balances/wallets
  - `/ChangeBonus`, `/ReferBonus`, `/MinWith` — Quick in-chat rate updates
  - `/pending`, `/approve <wid>`, `/decline <wid>` — In-chat payout processing
  - `/contactuser` & `/reply <user_id>` — Direct user messaging and support ticket replies
- **System Controls & Optional Video Rewards**: Configure `log_chat_id` + optional `log_topic_id` to route bot logs (new users, referrals, payouts, duplicate-IP bans, support) to a **Channel**, **Group**, **Forum Topic**, or **User PM**; toggle `maintenance_mode`, `notify_owner_new_user`, `notify_owner_withdrawal`, `do_log_bonus`, and optional referral-gated `/getvideo` tiers with `protect_content` + auto-delete timers.

---

## 2. User Feature List

### A. Onboarding, Profile Gate, Welcome Bonus & Security Gates
- **Account Profile Gate**: Checks the user's Telegram **avatar**, **`@username`**, and **nickname** on entry; users missing required fields see a checklist with a **✅ Check Profile** keyboard button before gaining entry.
- **Instant Welcome Bonus**: Valid accounts receive a dynamic one-time `welcome_bonus` immediately on `/start` before joining Force-Sub chats or passing verification (with duplicate claim protection).
- **Deep-Link Referral Attribution**: `/start <referrer_id>` links the user to their referrer (blocking self-referrals and duplicate attributions).
- **Force-Sub Join Flow**: Guided prompt listing only the unjoined required public/private channels and groups with direct join/invite buttons and an instant **✅ Check** verification button (`/joined`).
- **3-Step Verification Flow**:
  - **Step 1 — Captcha Code**: Simple reply-to-verify code with a **🔄 New Code** Reply Keyboard button.
  - **Step 2 — Phone Share**: One-tap native Telegram **📱 Share Phone Number** button.
  - **Step 3 — Web IP Check**: One-tap **🌐 Verify Connection** link to `/verify-ip` followed by **✅ Check** confirmation.

### B. Menu, Navigation & Earning
- **Clean Reply Keyboard Menu Everywhere**: Persistent Reply Keyboard dashboard (`/start`, `/homeMenu`, Balance/Profile, Invite, Withdraw, Tasks, Redeem, Leaderboard, Support, Statistics, and Admin Panel — with the Bonus button removed from the menu) plus support for custom Telegram `/` commands and dynamic button labels.
- **Periodic Claimable Bonus & Daily Streaks (`/bonus` command)**: Claim configurable bonus points every `bonus_cooldown_hours` via `/bonus` with progressive consecutive-day streak bonuses and an exact countdown (`Xh Ym Zs`) when on cooldown.
- **Top Referrers Leaderboard (`/top`)**: View top 10 referrers and referral earnings live.
- **Promo / Gift Codes (`/redeem`)**: Redeem admin-issued bonus codes once per account.
- **Task / Offer Wall (`/tasks`)**: Complete listed tasks/sponsor channels and claim one-time point rewards.
- **Invite & Earn (`/referral`)**: View personal referral link (`https://t.me/<bot>?start=<user_id>`), total invited count, total referral earnings, **🔗 Share Link** button, and **📋 My Referrals** list (`/checkReferralList`).

### C. Balance, History & Monetary Withdrawals
- **Live Balance & Overview (`/profile`)**: Displays available points, fiat equivalent value, locked balance (when a withdrawal is pending), referral stats, and saved wallet (`UPI ID`, etc.).
- **Recent Activity Ledger (`/checkHistory`)**: Shows the last 10 timestamped entries (welcome bonus, referral credits, bonus claims, admin adjustments, withdrawal requests/approvals/refunds).
- **Wallet Management (`/setwallet` / `/wallet`)**: Save or update payout destination with `/cancel` support, duplicate-wallet protection across accounts, and automatic wallet lock while a withdrawal is pending.
- **Guarded Monetary Withdrawals (`/withdraw`)**:
  - Validates wallet presence, available balance, single-pending-withdrawal limit, and configurable `min_withdraw` / `max_withdraw` bounds.
  - Reply Keyboard **☑️ Confirm Withdrawal** / **❌ Cancel Withdrawal** flow before locking points (`balance` → `locked_balance`).
  - Real-time status alerts when an admin approves or declines (refunds) the payout.

### D. Support, FAQs, Stats & Optional Unlocks
- **Direct Support (`/support` / `/report`)**: Message admins directly from inside the bot and receive direct admin replies (`/reply`).
- **Interactive FAQs (`/FAQs`)**: Browse dynamic FAQ topics via Reply Keyboard buttons.
- **Bot Statistics (`/statistics` / `/stats`)**: View global member count, total withdrawals, and request stats.
- **Optional Video Rewards (`/checkrefs`, `/getvideo`)**: When enabled by the admin, track referral milestone tiers and receive protected reward media.

---

## Project Structure

```text
├── api/
│   └── index.py            # Vercel serverless entrypoint
├── app/
│   ├── auth.py             # PBKDF2 hashing & HMAC session, magic-login & IP tokens
│   ├── config.py           # Minimal env settings & dynamic DB default seeds
│   ├── db.py               # MongoDB Atlas client & atomic repository
│   ├── geoip.py            # geoip2 + edge header IP geolocation resolver
│   ├── main.py             # FastAPI webhook, /verify-ip, health & cron cleanup routes
│   ├── telegram.py         # Async Telegram Bot API client (httpx)
│   ├── web_admin.py        # Web Admin Panel REST API & cookie auth routes
│   ├── web/
│   │   └── dashboard.html  # Single-file responsive Web Admin Dashboard UI
│   └── handlers/
│       ├── admin.py        # Telegram /admin, /panel, payout & rate commands
│       ├── common.py       # BotContext, dynamic templates, Force-Sub, log routing & clawback
│       ├── engage.py       # /top leaderboard, /redeem promo codes & /tasks offer wall
│       ├── router.py       # Update router, global verification gate & state machine
│       ├── support.py      # /support, /FAQs, /reply & /statistics
│       ├── user.py         # /start, welcome bonus, /homeMenu, /joined, /bonus, /referral
│       ├── verify.py       # 3-step Captcha, Phone & Web IP verification handlers
│       └── wallet.py       # /profile, /checkHistory, /setwallet, /withdraw & confirm
├── scripts/
│   └── set_webhook.py      # CLI helper to register Telegram webhook
├── tests/
│   └── test_bot.py         # 20 unit & FastAPI integration tests (in-memory Mongo mock)
├── .env.example
├── requirements.txt
└── vercel.json             # Explicit loop-free path rewrites via ?__path=...
```

---

## Setup & Deployment

### 1. MongoDB Atlas Setup
1. Create a cluster in [MongoDB Atlas](https://www.mongodb.com/atlas).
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

> **Note on Vercel Routing**: [vercel.json](vercel.json) maps explicit routes to `/api/index.py?__path=...` and `VercelRewritePathMiddleware` in `app/main.py` restores the original path so FastAPI routes (`/admin`, `/verify-ip`, `/api/webhook`, `/api/admin/*`) work cleanly in production.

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

---

## Credits

- Developed & maintained by **[CommonThread](https://t.me/commonthread)** — join our Telegram channel for updates, custom bots, and support: https://t.me/commonthread
