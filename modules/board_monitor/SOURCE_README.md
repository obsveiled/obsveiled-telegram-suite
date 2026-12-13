# Board Monitor

Telegram Board Monitoring & Archiving System.

## Modules

1. **Request Board Monitor** — monitors MasterPoll request-board messages and archives newly observed entries separated by the fixed 👤 marker.
2. **Keyword Alert** — watches selected Telegram groups/channels for new messages matching each user's configured keywords and sends near-real-time alerts with a link to the original message.
3. **Public Bot** — onboarding, board/source management, keyword settings, notification destinations, and plan-aware access.
4. **Owner Dashboard** — user/VIP/plan management, configurable benefits, monitoring health, and operational controls.

## Monitoring architecture

- Telegram Bot API handles public commands, menus, and outbound notifications.
- Telethon (MTProto) reads source chats through authorized monitoring identities.
- The Owner can provision one system-owned monitoring account.
- Each seller can connect one personal MTProto account using a local login script. Login codes and 2FA passwords stay on the seller's computer; only an RSA/AES-GCM encrypted session payload is sent to the bot.
- Each Request Board and Keyword Alert source selects either the system identity or that seller's personal identity.
- The worker discovers newly connected identities while running and supervises their connections.
- Request-board parsing/archive logic and keyword matching/delivery logic remain separate.

## Important constraints

- A monitoring identity must already have access to a source group/channel and be able to read its messages.
- Private message links only work for recipients who also have access to the source.
- Session strings are encrypted at rest. Never log or share raw session strings, login codes, 2FA passwords, or the server's transfer private key.
- `/disconnect_telegram` stops the bot from using the seller identity. It does not by itself terminate the Telegram authorization on Telegram's servers; the seller should also revoke that device under Telegram Settings → Devices when they want full revocation.
- Telegram may impose FloodWait or other limits. Respect server-provided wait durations; do not rotate accounts to evade limits.
- No system can guarantee capture of messages that were unavailable while every authorized listener was offline or lacked access.

## Development status

The repository contains:
- Public handlers for Request Board registration/archive browsing, Keyword Alert source and keyword management, notification destinations, personal monitoring accounts, and Owner controls.
- Async SQLAlchemy persistence for users, plans, VIP, boards, archives, keyword rules/sources/deliveries, monitoring identities, one-time session transfers, templates, and worker health.
- MasterPoll parsing and snapshot diffing using 👤.
- A Telethon event worker for new messages and edited Request Board messages, with dynamic identity supervision.
- Encrypted storage for system and seller MTProto sessions.
- A combined single-process supervisor for hosts that provide one application slot.
- Unit tests executed by GitHub Actions.

**The project is not yet production-ready or live-tested against Telegram.** CI verifies automated tests only; it does not prove that a real Telegram account can access a particular source or that a hosting provider can sustain the worker. Deployment requires persistent writable storage and the environment variables below.

## Setup

1. Copy `.env.example` to `.env` (or enter the same values in the hosting provider's secret environment settings).
2. Set `BOT_TOKEN`, `OWNER_TELEGRAM_IDS`, `API_ID`, and `API_HASH`.
3. Generate a Fernet key and set `SESSION_ENCRYPTION_KEY`:
   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
4. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
5. For one-app hosts, start the combined service:
   ```bash
   python -m app.combined
   ```
   On hosts with separate services, run `python -m app.main` and `python -m app.monitoring.worker` as separate long-running processes.
6. Run automated tests:
   ```bash
   python -m unittest discover -s tests -v
   ```

The default database is SQLite at `./data/board_monitor.db`. Ensure the host preserves the `data/` directory across restarts and deployments, and back it up securely. The database contains archived request text and encrypted MTProto session credentials.

## Monitoring account setup

### System-owned account

1. Set `API_ID`, `API_HASH`, and `SESSION_ENCRYPTION_KEY`.
2. Run `python scripts/setup_system_identity.py` in a secure interactive terminal.
3. Complete the Telegram login prompt. The session is encrypted before being saved to the database.
4. Add the system account to each source it must monitor and ensure it can read messages.

### Seller-owned account

1. Generate a transfer key pair locally:
   ```bash
   python scripts/generate_session_transfer_keys.py
   ```
2. Store the printed `SESSION_TRANSFER_PRIVATE_KEY_B64` value in the host's secret environment settings. Never commit or share it. The generated private-key file must remain private.
3. Restart the application once so the bot can load the transfer private key.
4. The seller sends `/connect_telegram` to the bot and downloads the public key and local login script.
5. The seller runs the script on their own computer. They enter API credentials, phone number, login code, and any 2FA password locally.
6. The script creates `board_monitor_encrypted_transfer.txt`. The seller sends only its `BM1:` ciphertext to the bot.
7. The bot validates the one-time token and stores the session encrypted. The seller can use `/my_monitoring_accounts` and `/disconnect_telegram`.

The seller must add their connected account to each source they want it to monitor. The login code and 2FA password are never sent to the bot.

## User commands

### General
- `/start`, `/menu`, `/help`, `/my_id`

### Request Board
- `/add_board` — register a MasterPoll message and choose the monitoring identity.
- `/my_boards` — list boards and archived counts.
- `/board_archive ID_BOARD [HALAMAN]` — browse archived entries.
- `/remove_board ID_BOARD` — pause a board without deleting its archive.

### Keyword Alert
- `/keyword_source_add` — add a group/channel and choose the monitoring identity.
- `/my_keyword_sources` — list configured sources.
- `/keyword_source_toggle ID on|off` — enable or pause a source.
- `/keyword_add TEXT` — add a keyword.
- `/my_keywords` — list keywords and source assignments.
- `/keyword_link ID_KEYWORD ID_SUMBER` — assign a keyword to a source.
- `/keyword_toggle ID on|off` — enable or pause a keyword.
- `/keyword_remove ID_KEYWORD` — delete a keyword.

### Monitoring accounts
- `/connect_telegram` — connect a personal account through local encrypted login.
- `/my_monitoring_accounts` — view the personal account connection.
- `/disconnect_telegram` — stop using the personal account.

### Notification destinations
- `/destination_add @username_or_chat_id` — add a VIP group/channel destination.
- `/my_destinations` — list destinations.
- `/destination_remove ID` — disable a destination.

## Owner commands

- `/owner_dashboard` — aggregate user, plan, board, source, and worker status.
- `/owner_user TELEGRAM_ID` — inspect one user's configuration.
- `/owner_templates` — edit user-facing message templates.
- `/owner_plans` — edit Basic/VIP limits and feature permissions.
- `/owner_vip TELEGRAM_ID DAYS` — grant or extend VIP.
- `/owner_vip TELEGRAM_ID permanent` — grant permanent VIP.
- `/owner_unvip TELEGRAM_ID` — revoke VIP.
- `/owner_vips` — list VIP subscriptions.

## Plan defaults

- **Basic:** 3 active Request Boards; DM notifications and daily digest; no group/channel destinations.
- **VIP:** 15 active Request Boards; DM, group, and channel destinations.
- Keyword Alert is initially disabled and its source/keyword quotas start at zero until the Owner configures them.
- All plan limits and feature permissions are database-backed and can be edited without code changes.
- A limit of `0` means the capability/quota is disabled.
- VIP expiry automatically returns the user to Basic while preserving archives and configuration.

## Editable bot wording

The Owner can edit the templates available in `app/templates.py` using `/owner_templates`. HTML Telegram formatting and supported placeholders are validated before saving. Inline button callbacks remain controlled by code.

The current template catalogue covers onboarding, menus/help, plan descriptions, board and keyword alerts, daily digest, VIP activation/expiry, usage limits, and generic errors. Some operational prompts and command responses are still hard-coded and will be moved into the template manager in a later pass.
