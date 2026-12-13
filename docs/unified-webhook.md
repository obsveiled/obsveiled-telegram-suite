# Unified Telegram Webhook and Queue

## Goal

The integrated bot has exactly one Telegram Bot API webhook: the Cloudflare Worker at `/telegram/webhook`.

- Public Link Scanner commands and active login input are handled by the scanner module in the Worker.
- Board Monitor messages, commands, and callbacks are written to a dedicated Cloudflare Durable Object queue.
- The Board Monitor Python process pulls queued updates from the Worker over outbound HTTPS, validates the queue secret, and feeds updates into the existing aiogram routers with `Dispatcher.feed_update`.
- The Python host exposes no public update endpoint and never calls `setWebhook`, `deleteWebhook`, or `start_polling`.
- The Board Monitor MTProto listener continues as a separate persistent task and uses the same bot token only for outbound messages.

## Worker routing

Scanner-specific commands: `/scan`, `/clearall`, `/resend`, and `/id`. `/cancel` is always routed to the scanner in private chats; if no scan is active, it replies that there is nothing to cancel. Plain text is routed to the scanner only while its login phase expects a phone number, OTP, or 2FA input (including the brief startup phase); once scanning is busy, ordinary text can go to Board Monitor. QR selection callbacks beginning with `scan_mode:` are also handled by the scanner. Other callbacks and commands go to Board Monitor.

Each user is limited to five scans in a rolling 60-minute window, with one active scan at a time. The initial reservation allows up to 60 minutes for GitHub Actions to claim a queued job; heartbeats then renew the lease and KV routing pointers.

## Queue behavior

- Worker enqueues the original Telegram update in the `BoardMonitorQueue` Durable Object and returns success only after the queue write completes.
- Telegram `update_id` values are deduplicated in a bounded recent-ID window.
- A single ordered consumer claims one update at a time using a temporary lease, dispatches it, then acknowledges it.
- If the Python process stops before acknowledgement, the lease expires and the update becomes claimable again.
- The queue is bounded to 5,000 pending updates. A full queue returns an error to Telegram so delivery can be retried instead of silently dropping an update.
- After 20 failed claims, an update is moved to a dead-letter record to prevent one poison update blocking later work. The record stores only update ID, attempt count, and move time; it deliberately does not retain the private message payload, so it cannot be replayed from dead-letter. Review counts and investigate failures; this is a potential lost update, not a zero-loss guarantee.
- Delivery is **at least once**, not mathematically exactly once: a crash after a handler performs an external side effect but before acknowledgement can cause a retry. Handlers with non-idempotent external effects must be reviewed during staging.

## Required Worker variables/secrets

- `BOT_TOKEN`: the single main bot token.
- `TELEGRAM_WEBHOOK_SECRET`: Telegram webhook secret token.
- `INTERNAL_SECRET`: scanner runner-to-Worker internal secret.
- `LOGIN_INPUT_KEY`: scanner input encryption key.
- `GITHUB_PAT`: token allowed to dispatch the integration repository's scan workflow.
- `GITHUB_REPO`: exactly `obsveiled/obsveiled-telegram-suite`.
- `BOARD_MONITOR_QUEUE_SECRET`: long random secret shared only with the Board Monitor Python process.

## Required Board Monitor runtime variables

- `BOT_TOKEN`: the same main bot token used by the Cloudflare Worker.
- `BOARD_MONITOR_QUEUE_URL`: the base HTTPS URL of the new unified Cloudflare Worker, without a path suffix.
- `BOARD_MONITOR_QUEUE_SECRET`: same secret as the Worker.
- Existing Board Monitor settings: `OWNER_TELEGRAM_IDS`, `API_ID`, `API_HASH`, `SESSION_ENCRYPTION_KEY`, `SESSION_TRANSFER_PRIVATE_KEY_B64`, `DATABASE_URL`, `TIMEZONE`.

## Safety requirements

1. Do not register Telegram's webhook until the Python runtime and new Worker are deployed and tested with a separate staging bot token.
2. Do not run `app.main` or `app.combined` in polling mode with the shared bot token.
3. Keep `app.monitoring.worker` persistent and give it durable database/session storage.
4. Do not share the old production Worker's KV or Durable Object namespaces with the new Worker.
5. Keep the original Public Link Scanner deployment available for rollback until the new webhook passes staging tests.
6. Use HTTPS for all Python-to-Worker queue requests; the Python service makes outbound requests only and does not need a public TLS endpoint.
7. Run Owner management and MTProto session-transfer commands only in private bot chats; the handlers enforce this.
