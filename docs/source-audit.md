# Source Audit — Initial Findings

Audit date: 2026-12-13

This is a source-level audit of the current default branches. It is not a live Telegram or production-host test.

## Source repositories

### Public Link Scanner

- Repository: https://github.com/obsveiled/telegram-public-link-scanner
- Default branch: main
- Visibility: private
- Current layout includes a Cloudflare Worker at cloudflare-worker/src/index.js, Python scan code under app/, and GitHub Actions workflows.
- Worker name in wrangler.toml: telegram-public-link-scanner.
- Existing bindings include KV SCAN_STATE and Durable Objects LOGIN_STATE and USER_STATE.
- GitHub Actions scan workflow uses Python 3.12, installs requirements, and runs app.scan_job with a 35-minute job timeout.
- The Worker currently owns Telegram webhook handling for the scanner and calls Telegram Bot API methods.
- README documents QR and OTP login, 2FA handling, cancellation, /clearall, encrypted temporary input, and a bounded scan scope.
- Deployment workflow watches the existing source repository and deploys its current Worker. Do not copy that production workflow unchanged into this integration repository.

### Board Monitor

- Repository: https://github.com/obsveiled/Board-Monitor
- Default branch: main
- Visibility: private
- Current layout includes an aiogram bot, SQLAlchemy models, a Telethon monitoring worker, handlers, services, scripts, and unit tests.
- app.main starts aiogram long polling with dispatcher.start_polling(bot).
- app.monitoring.worker is a long-running Telethon event listener and also creates an aiogram Bot for outbound notifications.
- app.combined is documented as a single-process supervisor for hosts with one application slot.
- Default database is SQLite at ./data/board_monitor.db; host storage must persist across restarts and deployments.
- README explicitly states the project is not production-ready and has not been live-tested against Telegram.
- The plan defaults are Basic: 3 active Request Boards and no group/channel destinations; VIP: 15 active Request Boards and group/channel destinations. The owner can edit plan limits and feature permissions.
- Request Board parser/archive uses the fixed 👤 separator.
- Session credentials are encrypted at rest; raw session material and private transfer keys must never be committed.

## Integration blockers to resolve

1. Both current applications appear to have their own bot token configuration. A single public bot requires one token and one webhook/update ingress.
2. Public Link Scanner currently handles Telegram webhook updates inside the Cloudflare Worker.
3. Board Monitor currently uses aiogram long polling. It cannot continue polling the same bot token after the unified Worker webhook is registered.
4. Board Monitor still needs a persistent Python/Telethon runtime and durable writable storage. Cloudflare Workers are not a replacement for this process.
5. Board Monitor's SQLite database needs a persistent volume or a deliberate migration to a managed database before production deployment.
6. Existing production webhook, Worker bindings, Actions secrets, and bot tokens must not be changed until a staging design is tested.

## Recommended integration direction

Use the Cloudflare Worker as the single Telegram webhook ingress. Keep the Public Link Scanner's scan workflow behind its existing internal state/dispatch interface. Forward Board Monitor updates to a private authenticated Python service running on a persistent host, where aiogram processes updates without polling and the Telethon listener remains long-running.

Before choosing the exact service topology, test the Board Monitor dispatcher in webhook/feed-update mode and verify the hosting provider's persistent storage and always-on process behavior. Outbound Telegram Bot API calls from both modules must use the same main bot token and must not compete for update polling.

No live bot token, webhook, production Worker, database, or hosting configuration was changed during this audit.

## Follow-up integration audit (2026-12-13)

The source-level integration has since been implemented in the new private repository:

- The root Cloudflare Worker is the single webhook ingress and routes scanner updates to the scanner module while enqueuing Board Monitor updates in a dedicated Durable Object queue.
- Board Monitor now uses a private HTTPS pull consumer with persistent aiogram FSM storage, plus a separate long-running Telethon runtime. The unified Procfile starts `app.suite_runtime`; there is no public FastAPI adapter and no legacy polling entry point.
- The Worker queue claim/ack routes check `BOARD_MONITOR_QUEUE_SECRET`; the Cloudflare ingress checks Telegram's webhook secret.
- Board Monitor feature flags and quotas are enforced during runtime for existing records, not only when new items are configured.
- User-specific controls and data views are restricted to private chats. Session transfer uses a one-time token and encrypted envelope; generated private key files are ignored by Git.
- Automated CI passes 58 Board Monitor tests, 5 scanner Python tests, and 17 Worker JavaScript tests on Python 3.12/3.13 (four jobs green; 80 distinct test cases).

The remaining blockers are live/staging concerns, not missing source integration: create a persistent host and durable database location, create new Cloudflare KV/DO resources, configure secrets, and test with a separate staging bot token. Queue delivery is at-least-once; dead-letter records intentionally retain metadata only, not message payloads. The old production Worker, production webhook, and original repositories remain untouched.
