# Source Import Status

Status as of 2026-12-13.

## Public Link Scanner

Imported under `modules/public_link_scanner`:
- Cloudflare Worker source
- Python bot handler/setup and scan runner
- configuration and requirements
- source README and deployment checklist
- non-production validation and scan workflow references

Intentionally not imported:
- the old production deployment workflow
- the old `wrangler.toml`, because it contains production account and KV identifiers
- the legacy `render.yaml`, to avoid accidentally deploying the old standalone webhook application

A new root-level `wrangler.toml` uses a new Worker name and placeholder KV namespace ID. Create a new KV namespace and configure secrets before any deployment.

## Board Monitor

The complete current source tree has been imported under `modules/board_monitor`, including:
- aiogram handlers and middleware
- SQLAlchemy database models
- request-board parser and archive services
- keyword alert services
- monitoring worker
- session vault and transfer services
- owner plan/template services
- scripts and existing tests

Integration additions:
- `app/webhook.py`: private aiogram update adapter; no Telegram polling or webhook registration.
- `app/suite_runtime.py`: runtime entry point for the private adapter and persistent MTProto monitor.
- `requirements-webhook.txt`: adapter dependencies.

## Integration progress

- [x] Preserve both original repositories.
- [x] Import Public Link Scanner source, including scan runner.
- [x] Import Board Monitor source and existing tests.
- [x] Add unified Worker routing to send scanner traffic to the scanner module and other updates to the Board Monitor adapter.
- [x] Add a private Board Monitor webhook adapter.
- [x] Add root scan workflow and CI checks.
- [x] Add new isolated Wrangler configuration template.
- [x] Run CI: 53 Board Monitor tests, 5 Public Link Scanner Python tests, and 11 Cloudflare Worker JavaScript tests pass; Python matrix covers 3.12 and 3.13.
- [ ] Deploy/test the Board Monitor adapter on a persistent host with durable storage.
- [ ] Create new Cloudflare KV/DO resources and configure Worker secrets.
- [ ] Test with a separate staging bot token.
- [ ] Migrate the production bot only after all staging checks pass.

**Status: not ready for Cloudflare deployment.**
