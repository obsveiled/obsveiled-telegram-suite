# Board Monitor Runtime

The Board Monitor runtime is a persistent Python service, not a Cloudflare Worker process.

## Working directory

Two deployment layouts are supported:

- **Repository-root deployment:** use the root `requirements.txt` and root `Procfile`. The Procfile changes into `modules/board_monitor` before starting the suite runtime.
- **Module-root deployment:** set the host's service root directory to `modules/board_monitor`, install its `requirements.txt`, then use the module's `Procfile`.

Use only one runtime process. For a local `.env` file, place it at `modules/board_monitor/.env`; host-managed environment variables are preferred. The default SQLite path is relative to `modules/board_monitor`.

## Install

Repository root:

```bash
python -m pip install -r requirements.txt
```

Module root:

```bash
python -m pip install -r requirements.txt
```

## Start command

```bash
python -m app.suite_runtime
```

The included Procfiles use the same start command.

Run exactly one runtime replica for this database/monitoring identity set. Multiple replicas can open duplicate Telethon listeners and duplicate notifications; horizontal scaling needs distributed coordination that is not implemented yet.

The runtime starts:
- Authenticated Cloudflare Durable Object queue consumer using outbound HTTPS.
- Persistent Telethon monitoring worker.
- VIP expiry and daily digest background notifiers.

It does **not** expose an HTTP server, start aiogram polling, or register/delete the Telegram webhook. Cloudflare Worker is the only Telegram update ingress.

Conversation form state (aiogram FSM) is stored in the SQL database, so an ordinary service restart does not erase an in-progress multi-step setup. This depends on the database itself being on durable storage and available after restart.

## Plan enforcement

Plan features and quotas are enforced both when users configure items and when the monitoring worker processes events. A plan downgrade or Owner limit change therefore affects existing records, not only new additions.

- Basic defaults to 3 monitored Request Boards; VIP defaults to 15.
- If the Request Board feature is disabled or a user has more active boards than the current limit, only the oldest active board IDs within the limit are monitored. Other records remain saved and appear as paused in `/my_boards`.
- Keyword Alert matching requires the feature to be enabled and is limited to the first configured keyword rules and active sources by record ID. Paused rules/sources remain saved; deleting a keyword frees a keyword slot, while deactivating a source frees a source slot.
- Group/channel delivery is checked against the current plan at send time. Basic defaults disallow both; VIP defaults allow both. Existing destinations that are no longer permitted remain listed as plan-restricted and are not sent to.
- Owner can change these defaults and limits through the private Owner plan controls.

## Required environment

Copy the names from `.env.example` into the host's secret/environment settings. In addition to existing Board Monitor values, configure:

- `BOT_TOKEN`: the same main bot token configured on Cloudflare.
- `BOARD_MONITOR_QUEUE_URL`: base HTTPS URL of the unified Cloudflare Worker.
- `BOARD_MONITOR_QUEUE_SECRET`: long random secret matching the Worker secret.
- `DATABASE_URL`: point to durable storage; do not use an ephemeral filesystem for production.

Keep the `data/` directory persistent if using SQLite. Back up the database securely because it contains archived request text and encrypted Telegram sessions.

## Queue delivery semantics

The queue uses a lease and acknowledgement. If the Python process stops before acknowledgement, the item is retried after lease expiry. This is at-least-once delivery: if a handler completed an external side effect but the process stopped before ack, that side effect may be repeated. After 20 failed claims, only dead-letter metadata is retained, not the original update payload; it cannot be replayed from that list. Review idempotency and dead-letter counts during staging.

## Important

Do not use `python -m app.main` or `python -m app.combined` for the unified bot. Those start polling and would conflict with the Cloudflare webhook. Do not run a second webhook consumer for the same token.

This is an integration runtime entry point; it still requires a staging deployment and end-to-end tests before production.
