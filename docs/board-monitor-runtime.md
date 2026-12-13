# Board Monitor Runtime

The Board Monitor runtime is a persistent Python service, not a Cloudflare Worker process.

## Working directory

Two deployment layouts are supported:

- **Repository-root deployment:** use the root `requirements.txt` and root `Procfile`. The Procfile changes into `modules/board_monitor` before starting the suite runtime.
- **Module-root deployment:** set the host's service root directory to `modules/board_monitor`, then use `requirements-webhook.txt` and the module's `Procfile`.

Use only one runtime process. For a local `.env` file, place it at `modules/board_monitor/.env`; host-managed environment variables are preferred. The default SQLite path is relative to `modules/board_monitor`.

## Install

```bash
python -m pip install -r requirements-webhook.txt
```

## Start command

```bash
python -m app.suite_runtime
```

The included `Procfile` uses the same start command.

Run exactly one runtime replica for this database/monitoring identity set. Multiple replicas can open duplicate Telethon listeners and duplicate notifications; horizontal scaling needs distributed coordination that is not implemented yet.

The runtime starts:
- FastAPI private update adapter at `0.0.0.0:$PORT` (default 8080).
- Persistent Telethon monitoring worker.
- VIP expiry and daily digest background notifiers inside the adapter.

All personal configuration and data views are private-chat only: account/membership, Request Board, Keyword Alert, notification destinations, monitoring-account transfer, and Owner controls. Groups/channels are destinations for permitted outbound notifications, not places to manage personal settings.

It does **not** start aiogram polling and does **not** register or delete the Telegram webhook. Cloudflare Worker is the only Telegram update ingress.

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
- `BOARD_MONITOR_INTERNAL_SECRET`: a long random secret matching the Cloudflare Worker secret.
- `PORT`: hosting platform's assigned HTTP port, if provided.
- `DATABASE_URL`: point to durable storage; do not use an ephemeral filesystem for production.

Keep the `data/` directory persistent if using SQLite. Back up the database securely because it contains archived request text and encrypted Telegram sessions.

## Important

Do not use `python -m app.main` or `python -m app.combined` for the unified bot. Those start polling and would conflict with the Cloudflare webhook. Do not run a second webhook consumer for the same token.

This is an integration runtime entry point; it still requires a staging deployment and end-to-end tests before production.
