# Silly Development staging deployment

This guide is for a **separate staging server** for the unified suite. It must not replace or modify the existing FadeHost Username Scanner deployment.

## Current deployment gate

The user previously received the Silly Development panel message that all free servers were full. Do not repeatedly create servers or switch to a paid plan to work around that capacity limit. Wait until the panel allows a free Python server to be created.

The free server is modest: 256 MB RAM, 25% CPU and 1 GB disk. The account allowance is up to two free servers, but node capacity can still prevent creation. The free databases are capped at 50 MiB each; this project should use its local SQLite database on the server disk for staging rather than putting an expanding archive database in that small quota.

## Network-security blocker — do not deploy yet

Silly Development's Python servers expose an address and port, but the provider does not supply a domain name or HTTPS certificate for that server endpoint. The current integration sends Board Monitor updates from the Cloudflare Worker to FastAPI over an HTTP request.

**Do not point `BOARD_MONITOR_WEBHOOK_URL` at a plain `http://` server address.** Telegram updates can contain private chat content and session-transfer payloads; sending them over unencrypted public HTTP is not acceptable. The internal-secret header does not encrypt the request.

Before staging on Silly Development, one of these must be completed:
- provide a trusted HTTPS origin for the FastAPI adapter, or
- redesign the handoff so the Worker stores updates in Cloudflare and the Python process retrieves them outbound over HTTPS (pull-based queue).

Until one of those is implemented and tested, keep the staging server undeployed and the production Worker/webhook untouched.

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
- `BOARD_MONITOR_INTERNAL_SECRET`: a new random secret for staging. It must later match the staging Cloudflare Worker secret.
- `SESSION_ENCRYPTION_KEY`: a newly generated Fernet key for staging.
- `SESSION_TRANSFER_PRIVATE_KEY_B64`: a staging-only private key generated locally using `modules/board_monitor/scripts/generate_session_transfer_keys.py`.
- `DATABASE_URL`: `sqlite+aiosqlite:///./data/board_monitor.db`
- `TIMEZONE`: `Asia/Jakarta`

The startup command changes into `modules/board_monitor`, so the relative SQLite path resolves to `modules/board_monitor/data/board_monitor.db` under the server's working tree. This path is excluded from Git by both repository ignore rules. Confirm the database file remains present after a test redeploy before storing real user data. Download a manual copy from the server file manager before risky deploys; the free tier does not include automatic backups.

Never paste tokens, API hashes, encryption keys, session files, or database contents into chat or commit them to the repository.

## Staging sequence

1. Confirm the bot starts and the health endpoint is reachable on the port supplied by the host.
2. Only after the network-security blocker above is resolved, create separate staging Cloudflare Worker resources: a new Worker name, a new KV namespace, and new Durable Object instances. Do not bind the production `SCAN_STATE` KV or production Durable Objects.
3. Configure the staging Worker with the staging bot token, webhook secret, internal secret, and GitHub dispatch credential as required by the Worker configuration.
4. Register the staging bot webhook only after the staging Worker is deployed and its health check passes.
5. Test private-chat routing, scanner OTP/QR/cancel/clearall, Request Board parsing/archive/deduplication, Keyword Alert, Basic/VIP quotas, owner controls, and session transfer.
6. Restart the Python server and redeploy it. Verify the database and FSM state survive both operations.
7. Test one simulated listener disconnect and confirm the monitor reconnects without duplicate deliveries.
8. Only after every test passes should a separate production migration plan be considered.

## Resource caveat

The free server has only 256 MB RAM and 25% CPU. This combined FastAPI + aiogram + Telethon process may be close to the memory limit. Treat the first deployment as a resource and compatibility test, monitor memory during startup and while a listener is connected, and do not put production users or sessions on it until it stays below the limit without restarts. If it repeatedly reaches the cap, stop the staging test; do not compensate by running multiple replicas.

## Production safety

- Existing FadeHost Username Scanner remains separate and untouched.
- The original `telegram-public-link-scanner` and `Board-Monitor` repositories remain untouched.
- The current production Cloudflare Worker, KV, Durable Objects, webhook, and secrets remain untouched.
- The staging bot must use a different Telegram bot token and different Cloudflare resources.
