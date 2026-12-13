# Obsveiled Telegram Suite

Private integration repository for a single Telegram bot that combines:

- **Public Link Scanner** — migrated from https://github.com/obsveiled/telegram-public-link-scanner.
- **Board Monitor** — migrated from https://github.com/obsveiled/Board-Monitor.

## Repository safety rules

1. The two source repositories are preserved and must not be deleted, archived, overwritten, or repurposed.
2. Username Scanner is a separate project and remains at https://github.com/obsveiled/telegram-username-scanner, deployed on FadeHost. It is out of scope.
3. Do not copy secrets, bot tokens, Telegram API credentials, raw MTProto sessions, encryption keys, or production database files into Git.
4. Do not deploy or change the existing production Worker until the integration has passed review and tests.
5. Migrate incrementally and keep a rollback path to the original deployments.

## Target architecture

- One Telegram bot token and one update-ingress path.
- A unified bot router and shared user/membership/owner-management layer.
- Separate Public Link Scanner and Board Monitor domain modules.
- Cloudflare Worker as the public webhook/API edge and coordinator.
- Persistent Python/Telethon background runtime for Board Monitor's MTProto listeners; Cloudflare Workers are not used as a permanent Telethon process host.
- GitHub Actions remains an on-demand execution environment for the Public Link Scanner unless the audited implementation calls for a safer alternative.
- Durable storage and idempotent jobs; no production state may depend only on ephemeral process memory.

## Current status

This repository is the new integration workspace. Initial integration scaffolding and architecture documentation are being prepared. It is **not yet ready for Cloudflare deployment**.

See: docs/architecture.md, docs/migration-plan.md, and docs/decisions.md.
