# Source Import Status

Status as of 2026-12-13: initial, non-deployable source staging only.

## Public Link Scanner

Imported under modules/public_link_scanner:
- Cloudflare Worker source
- Bot handler/setup files
- app configuration and entry point
- requirements and render configuration
- source README, deployment checklist, and non-production scan/validation workflow references

Not imported:
- app/scan_job.py (the key Python scan runner)
- wrangler.toml (contains live Cloudflare account/binding identifiers and must be recreated for the new environment)
- production deploy-worker workflow (must not be copied because it would risk deploying from this new integration repository)
- empty package initializer files

The Public Link Scanner module is therefore incomplete and must not be treated as runnable from this repository yet.

## Board Monitor

Imported under modules/board_monitor:
- source README and environment example
- requirements
- app/main.py
- app/combined.py
- app/config.py
- app/database.py
- app/monitoring/worker.py

Not yet imported:
- all handlers
- keyword alert and request-board services/parsers/archive services
- plan/template/session services and vault
- scripts
- tests
- package initializer files

The Board Monitor module is therefore incomplete and must not be treated as runnable from this repository yet.

## Safety

- The original source repositories remain untouched.
- No production secrets, raw sessions, database files, or live Cloudflare binding configuration were copied.
- No Cloudflare Worker or Telegram webhook was changed.
- Do not deploy this repository until both source imports are complete, the unified webhook architecture is implemented, and staging tests pass.
