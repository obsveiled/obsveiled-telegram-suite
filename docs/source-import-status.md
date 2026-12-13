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
- `app/webhook.py`: aiogram dispatcher lifecycle and `feed_update` entry point; no public HTTP endpoint, Telegram polling, or webhook registration.
- `app/queue_consumer.py`: authenticated outbound-HTTPS pull consumer with lease/ack handling.
- `app/suite_runtime.py`: runtime entry point for the queue consumer and persistent MTProto monitor.
- Root `requirements.txt`: installs the Board Monitor runtime dependencies for repository-root deployment.

## Integration progress

- [x] Preserve both original repositories.
- [x] Import Public Link Scanner source, including scan runner.
- [x] Import Board Monitor source and existing tests.
- [x] Add unified Worker routing to send scanner traffic to the scanner module and other updates to the Board Monitor adapter.
- [x] Add a private Board Monitor webhook adapter.
- [x] Add root scan workflow and CI checks.
- [x] Add new isolated Wrangler configuration template.
- [x] Run CI after queue refactor: 58 Board Monitor tests, 5 Public Link Scanner Python tests, and 17 Cloudflare Worker JavaScript tests pass; Python matrix covers 3.12 and 3.13 (four jobs green).
- [ ] Deploy/test the Board Monitor queue consumer and Telethon runtime on a persistent host with durable storage.
- [ ] Create new Cloudflare KV/DO resources and configure Worker secrets.
- [ ] Test with a separate staging bot token.
- [ ] Migrate the production bot only after all staging checks pass.

**Status: CI-green, but not ready for staging or Cloudflare deployment until live-host and end-to-end checks pass.**
