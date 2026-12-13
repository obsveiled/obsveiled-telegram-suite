# Silly Development staging deployment

This guide is for a **separate staging server** for the unified suite. It must not replace or modify the existing FadeHost Username Scanner deployment.

## Capacity gate

The user previously received the Silly Development panel message that all free servers were full. Do not repeatedly create servers or switch to a paid plan to work around that capacity limit. Wait until the panel allows a free Python server to be created.

The free server is modest: 256 MB RAM, 25% CPU and 1 GB disk. The account allowance is up to two free servers, but node capacity can still prevent creation. The free databases are capped at 50 MiB each; this project should use its local SQLite database on the server disk for staging rather than putting an expanding archive database in that small quota.

## Network design

The integration now uses a pull-based queue. The Cloudflare Worker stores Board Monitor Telegram updates in a dedicated Durable Object. The Python service makes outbound HTTPS requests to claim and acknowledge updates. It does not expose a public HTTP endpoint, so the provider's lack of a domain or HTTPS certificate for the server itself is no longer a transport blocker.

The Python process still must have outbound HTTPS access to the Cloudflare Worker. Do not reintroduce a public HTTP webhook adapter or send Telegram update payloads over unencrypted HTTP.

## Create the staging server

1. Create one free Python server in Silly Development when free capacity is available.
2. Connect only the private repository `obsveiled/obsveiled-telegram-suite` through the panel's GitHub integration.
3. Deploy the repository root. Do not link either original source repository.
4. Let the panel install dependencies from the root `requirements.txt`.
5. Set the startup command to:

   ```bash
   cd modules/board_monitor && python -m app.suite_runtime
   ```

6. Run exactly one server instance. Do not add a second replica: each replica would start another Telethon listener and could duplicate notifications.

## Environment variables

Set these in the server's environment settings, never in Git:

- `BOT_TOKEN`: a dedicated staging bot token from BotFather, not the production bot token.
- `OWNER_TELEGRAM_IDS`: the owner's numeric Telegram ID(s), comma-separated.
- `API_ID` and `API_HASH`: Telegram MTProto app credentials.
- `BOARD_MONITOR_QUEUE_URL`: base HTTPS URL of the new staging Cloudflare Worker, without a path suffix.
- `BOARD_MONITOR_QUEUE_SECRET`: a long random secret matching the staging Worker secret.
- `SESSION_ENCRYPTION_KEY`: a newly generated Fernet key for staging.
- `SESSION_TRANSFER_PRIVATE_KEY_B64`: a staging-only private key generated locally using `modules/board_monitor/scripts/generate_session_transfer_keys.py`.
- `DATABASE_URL`: `sqlite+aiosqlite:///./data/board_monitor.db`
- `TIMEZONE`: `Asia/Jakarta`

The startup command changes into `modules/board_monitor`, so the relative SQLite path resolves to `modules/board_monitor/data/board_monitor.db` under the server's working tree. This path is excluded from Git by both repository ignore rules. Confirm the database file remains present after a test redeploy before storing real user data. Download a manual copy from the server file manager before risky deploys; the free tier does not include automatic backups.

Never paste tokens, API hashes, encryption keys, session files, queue secrets, or database contents into chat or commit them to the repository.

## Staging sequence

1. Wait until free server capacity is available; do not change the existing FadeHost app.
2. Create separate staging Cloudflare resources: a new Worker name, a new KV namespace, and new Durable Object instances. Do not bind the production `SCAN_STATE` KV or production Durable Objects.
3. Configure the staging Worker with the staging bot token, webhook secret, scanner internal secret, queue secret, and GitHub dispatch credential as required by the Worker configuration.
4. Configure the Python environment variables above. Confirm it can reach the staging Worker over HTTPS and starts polling the queue.
5. Register the staging bot webhook only after the staging Worker is deployed and its health check passes.
6. Test private-chat routing, scanner OTP/QR/cancel/clearall, Request Board parsing/archive/deduplication, Keyword Alert, Basic/VIP quotas, owner controls, and session transfer.
7. Stop the Python process after claiming a test update but before acknowledgement; verify the update is delivered again after its lease expires. Confirm normal updates are acknowledged and removed from the active queue.
8. Restart the Python server and redeploy it. Verify the database and FSM state survive both operations.
9. Test one simulated listener disconnect and confirm the monitor reconnects without duplicate deliveries.
10. Only after every test passes should a separate production migration plan be considered.

## Resource caveat

The free server has only 256 MB RAM and 25% CPU. The combined aiogram + queue consumer + Telethon process may be close to the memory limit. Treat the first deployment as a resource and compatibility test, monitor memory during startup and while a listener is connected, and do not put production users or sessions on it until it stays below the limit without restarts. If it repeatedly reaches the cap, stop the staging test; do not compensate by running multiple replicas.

## Production safety

- Existing FadeHost Username Scanner remains separate and untouched.
- The original `telegram-public-link-scanner` and `Board-Monitor` repositories remain untouched.
- The current production Cloudflare Worker, KV, Durable Objects, webhook, and secrets remain untouched.
- The staging bot must use a different Telegram bot token and different Cloudflare resources.
