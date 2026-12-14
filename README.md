# Obsveiled Telegram Suite

Private integration repository for one Telegram bot combining:

- **Public Link Scanner** — source: https://github.com/obsveiled/telegram-public-link-scanner
- **Board Monitor** — source: https://github.com/obsveiled/Board-Monitor

## Separate project

Username Scanner is intentionally excluded. It remains its own bot and repository on FadeHost. It must not be migrated into this suite.

## Repository safety rules

1. The two source repositories are preserved and must not be deleted, archived, overwritten, or repurposed.
2. Do not copy secrets, bot tokens, Telegram API credentials, raw MTProto sessions, encryption keys, local databases, or production artifacts into Git.
3. Do not deploy or change the existing production Worker or webhook until the integration has passed staging tests.
4. Migrate incrementally and keep a rollback path to the original deployments.

## Target architecture

- One Telegram bot token and one public update ingress.
- Cloudflare Worker receives Telegram webhook updates and routes them.
- Public Link Scanner handles scan commands and active QR/OTP/2FA input in the Worker.
- Other updates are persisted in a dedicated Cloudflare Durable Object queue; the Python runtime pulls and acknowledges them over outbound HTTPS.
- Board Monitor's aiogram routers process updates through `Dispatcher.feed_update`; it does not poll Telegram or register a webhook.
- Board Monitor's Telethon listener remains a persistent Python background process on a host with durable storage.
- GitHub Actions runs the Public Link Scanner's temporary Telethon scan job.
- Both modules use the same numeric Telegram user ID as the account identity, while their persistence remains separate by design: Board Monitor stores Basic/VIP membership and Owner settings in SQL; Public Link Scanner stores its independent rolling quota and active scan lease in Cloudflare Durable Objects. No cross-module database merge is planned for the initial release.

## Current implementation status

- [x] New private integration repository created.
- [x] Both original source trees imported without changing the originals.
- [x] Single-webhook routing added to the Cloudflare Worker source.
- [x] Durable Object queue, HTTPS pull consumer, persistent FSM storage, and runtime entry point added.
- [x] Root Procfile and root requirements wrapper support repository-root deployment; CI validates both.
- [x] Basic/VIP features and quotas are enforced at runtime for Request Board, Keyword Alert, and group/channel delivery.
- [x] Personal settings, account transfer, archives, and Owner controls are restricted to private chats.
- [x] Unified `/start` menu added for Public Link Scanner, Board Monitor, account, and membership.
- [x] Group & Channel Manager added as a separate module: member-only lists, pagination, per-item confirmation, and fresh membership validation before Leave (real-account staging test still pending).
- [x] Root GitHub Actions workflow dispatch and CI checks added.
- [x] Pull-queue regression suite passes on Python 3.12 and 3.13: 58 Board Monitor tests, 5 scanner Python tests, and 17 Worker JavaScript tests (80 distinct test cases; four CI jobs green).
- [x] Isolated Wrangler config created with a placeholder KV namespace ID.
- [x] Queue refactor CI passed on the current main commit: https://github.com/obsveiled/obsveiled-telegram-suite/actions/runs/49106054521.
- [ ] Deploy and test the Board Monitor adapter on a persistent host with durable storage.
- [ ] Create new Cloudflare KV/DO resources and configure secrets.
- [ ] Test the entire flow with a separate staging bot token.
- [x] Define the initial account policy: shared Telegram ID, Board Monitor Basic/VIP, and separate Public Link Scanner quota.
- [ ] Production cutover with rollback.

**Not ready for staging or production deployment yet.** CI is green, but real-host persistence/resource checks, staging Telegram routing, session transfer, and end-to-end behavior still require verification. No production webhook, production Worker, existing source repository, or live bot configuration has been changed.

## Next documents

- `docs/source-audit.md`
- `docs/source-import-status.md`
- `docs/unified-webhook.md`
- `docs/board-monitor-runtime.md`
- `docs/group-channel-manager.md`
- `docs/sillydev-staging.md`
- `docs/cloudflare-deployment-checklist.md`
- `docs/migration-plan.md`
