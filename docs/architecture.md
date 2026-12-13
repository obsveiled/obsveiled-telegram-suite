# Target Architecture

## User-facing entry point

One Telegram bot is the only public bot for the combined suite. Its main menu routes users to Public Link Scanner, Board Monitor, Account and membership, and Owner controls.

Username Scanner is deliberately excluded and remains an independent FadeHost deployment and repository.

## Runtime boundaries

### Cloudflare edge

The Cloudflare Worker is responsible for the Telegram webhook, request validation, routing, lightweight coordination, and APIs. It must not attempt to hold a permanent Telethon connection.

### Public Link Scanner execution

The existing Public Link Scanner uses a Cloudflare Worker plus GitHub Actions to execute Python/Telethon on demand. Preserve its QR/OTP flow, per-user ownership checks, cancellation, cleanup, and current scan scope during migration. Audit all secrets and callbacks before changing its webhook or repository references.

### Board Monitor execution

Board Monitor uses Python/aiogram for bot interactions and Telethon for persistent MTProto event monitoring. The target design must separate bot update ingress from the long-running MTProto listener. The listener may remain on a persistent Python host while communicating with the Cloudflare edge through authenticated internal APIs or a durable queue.

Do not run both polling and webhook consumers for the same bot token. The integrated design must have exactly one update-ingress mechanism.

## Data and identity

The current Board Monitor has its own SQLAlchemy persistence models for users, plans, VIP subscriptions, request boards, archived entries, keyword rules, monitoring identities, templates, destinations, and worker heartbeats. Public Link Scanner has separate KV/Durable Object state for scan and login workflows.

Do not force an immediate schema merge. First map ownership, identifiers, retention, and migration requirements. Keep MTProto sessions encrypted and never expose raw session material to Cloudflare logs or GitHub.

## Membership

Preserve the existing Board Monitor rules:
- Basic: up to 3 active boards; no group/channel delivery.
- VIP: up to 15 active boards; group/channel delivery enabled.
- Owner-editable benefits and message templates remain configurable through the bot.

Current policy: Basic/VIP entitlements apply to Board Monitor only. Public Link Scanner remains available independently with a limit of five scans per rolling 60 minutes and one active scan per Telegram user. Both modules identify the same Telegram account by its numeric Telegram user ID, but their quota and membership persistence are intentionally separate. Do not change this policy without an explicit product decision.

## Reliability and security

- Enforce per-user isolation and authorization at every module boundary.
- Make scan/monitor jobs idempotent.
- Persist queue and archive state.
- Respect Telegram FloodWait durations; do not rotate accounts to evade limits.
- Keep production secrets in Cloudflare/GitHub/FadeHost secret stores, never in source.
- Preserve a rollback path until the unified bot is validated with real Telegram integration tests.
