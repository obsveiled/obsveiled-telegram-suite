# Board Monitor Runtime

The Board Monitor runtime is a persistent Python service, not a Cloudflare Worker process.

## Working directory

Set the service's working/root directory to `modules/board_monitor` (the folder contains a `Procfile`), or run commands from that directory.

## Install

```bash
python -m pip install -r requirements-webhook.txt
```

## Start command

```bash
python -m app.suite_runtime
```

The included `Procfile` uses the same start command.

Run exactly one runtime replica for this database/monitoring identity set. Multiple replicas can open duplicate Telethon listeners and duplicate notifications; horizontal scaling needs distributed coordination that is not implemented yet.\n\nThe runtime starts:
- FastAPI private update adapter at `0.0.0.0:$PORT` (default 8080).
- Persistent Telethon monitoring worker.
- VIP expiry and daily digest background notifiers inside the adapter.

It does **not** start aiogram polling and does **not** register or delete the Telegram webhook. Cloudflare Worker is the only Telegram update ingress.

Conversation form state (aiogram FSM) is stored in the SQL database, so an ordinary service restart does not erase an in-progress multi-step setup. This depends on the database itself being on durable storage and available after restart.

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
