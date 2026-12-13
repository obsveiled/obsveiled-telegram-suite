# Unified Telegram Webhook

## Goal

The integrated bot has exactly one Telegram Bot API webhook: the Cloudflare Worker at `/telegram/webhook`.

- Public Link Scanner commands and active login input are handled by the scanner module in the Worker.
- Board Monitor messages, commands, and callbacks are forwarded to the private Board Monitor update adapter.
- The adapter validates an internal shared secret and feeds updates into the existing aiogram routers with `Dispatcher.feed_update`.
- The adapter never calls `setWebhook`, `deleteWebhook`, or `start_polling`.
- The Board Monitor MTProto listener continues as a separate persistent process and uses the same bot token only for outbound messages.

## Worker routing

Scanner-specific commands: `/scan`, `/clearall`, `/resend`, and `/id`. `/cancel` is always routed to the scanner in private chats; if no scan is active, it replies that there is nothing to cancel. Plain text is routed to the scanner only while its login phase expects a phone number, OTP, or 2FA input (including the brief startup phase); once scanning is busy, ordinary text can go to Board Monitor. QR selection callbacks beginning with `scan_mode:` are also handled by the scanner. Other callbacks and commands go to Board Monitor.

Each user is limited to five scans in a rolling 60-minute window, with one active scan at a time. The initial reservation allows up to 60 minutes for GitHub Actions to claim a queued job; heartbeats then renew the lease and KV routing pointers. A queued workflow is not marked stale while its one-time dispatch key remains present. After a runner claims the job, a missing heartbeat for three minutes marks that claimed request stale; a live heartbeat is checked more strictly.

All other updates are forwarded to `BOARD_MONITOR_WEBHOOK_URL` using the `x-suite-internal-secret` header.

## Required Worker variables/secrets

- `BOT_TOKEN`: the single main bot token.
- `TELEGRAM_WEBHOOK_SECRET`: Telegram webhook secret token.
- `INTERNAL_SECRET`: scanner runner-to-Worker internal secret.
- `LOGIN_INPUT_KEY`: scanner input encryption key.
- `GITHUB_PAT`: token allowed to dispatch the integration repository's scan workflow.
- `GITHUB_REPO`: exactly `obsveiled/obsveiled-telegram-suite`.
- `BOARD_MONITOR_WEBHOOK_URL`: private/restricted HTTPS endpoint ending in `/internal/telegram/update`.
- `BOARD_MONITOR_INTERNAL_SECRET`: long random secret matching the Board Monitor adapter environment.

## Required Board Monitor runtime variables

- `BOT_TOKEN`: the same main bot token used by the Cloudflare Worker.
- `BOARD_MONITOR_INTERNAL_SECRET`: same secret as Worker.
- Existing Board Monitor settings: `OWNER_TELEGRAM_IDS`, `API_ID`, `API_HASH`, `SESSION_ENCRYPTION_KEY`, `SESSION_TRANSFER_PRIVATE_KEY_B64`, `DATABASE_URL`, `TIMEZONE`.

## Safety requirements

1. Do not register Telegram's webhook until the private adapter is deployed and tested.
2. Do not run `app.main` or `app.combined` in polling mode with the shared bot token.
3. Keep `app.monitoring.worker` persistent and give it durable database/session storage.
4. Do not share the old production Worker's KV or Durable Object namespaces with the new Worker.
5. Keep the original Public Link Scanner deployment available for rollback until the new webhook passes staging tests.
6. Configure the adapter URL to accept traffic only from the Cloudflare Worker where the hosting provider supports network restrictions; the internal secret remains mandatory regardless.
7. Run Owner management and MTProto session-transfer commands only in private bot chats; the handlers enforce this.
