# Migration Plan

## Phase 0 — Source and deployment audit

- [x] Confirm both source repositories exist and are accessible.
- [x] Create a new private integration repository.
- [x] Audit default branches, source layouts, workflows, runtime dependencies, environment variable names, database assumptions, and existing tests.
- [ ] Identify the exact active production bot token/webhook owner without exposing token values.
- [ ] Confirm the Board Monitor hosting provider and durable persistence location.
- [x] Review the existing user-facing commands, callback routing, and Owner/member features.

The source-level findings and live-deployment unknowns are recorded in `docs/source-audit.md`.

## Phase 1 — Safe source import

- [x] Import the complete Board Monitor source tree under `modules/board_monitor`.
- [x] Import the Public Link Scanner source and scan runner under `modules/public_link_scanner`.
- [x] Keep production Wrangler identifiers and production deployment workflow out of the new repository.
- [x] Add root ignore rules for secrets, sessions, local databases, and runtime files.
- [x] Add integration-specific CI and source import documentation.
- [x] Add Cloudflare Worker/Durable Object tests for login input phases, single-use input, active-scan leases, quota limits, webhook-secret rejection, and QR-mode routing/cancellation.
- [x] Add automated persistent-FSM tests, including state/data recovery and per-user isolation.
- [x] Fix scan queue stale detection and use a rolling 60-minute per-user quota; add regression coverage.
- [x] Restrict Owner controls and MTProto session transfer to private chats.
- [x] Preserve both original repositories without modifying or deleting them.

## Phase 2 — Unified bot ingress (code implementation)

- [x] Implement a single Cloudflare Worker webhook router.
- [x] Route Public Link Scanner commands and active QR/OTP/2FA input to the scanner module.
- [x] Store other Telegram updates in a dedicated Cloudflare Durable Object queue.
- [x] Pull updates from the queue over outbound HTTPS and feed them through aiogram `Dispatcher.feed_update`, without a public adapter, polling, or webhook registration.
- [x] Add a unified `/start` menu for Public Link Scanner, Board Monitor, account, and membership.
- [x] Persist Board Monitor multi-step conversation state in the SQL database and test restart-safe state/data round trips.
- [x] Keep the Board Monitor MTProto listener as a persistent Python process.
- [ ] Verify the combined flow with a staging bot token and real Telegram updates.

## Phase 3 — Shared management

- [x] Define the shared logical account identity as Telegram user ID; keep Board Monitor Owner permissions scoped to its SQL-backed module.
- [x] Preserve Board Monitor Basic/VIP defaults: 3/15 active boards and group/channel delivery restricted to VIP.
- [x] Preserve Owner-editable Board Monitor plan limits, benefits, and message templates.
- [x] Enforce Request Board and Keyword Alert features/quotas at runtime, including existing records after plan changes.
- [x] Enforce Basic/VIP DM/group/channel permissions at notification delivery time and display plan-paused records to users.
- [x] Keep Public Link Scanner membership-independent for the initial release; enforce five scans per rolling 60 minutes and one active scan per user.
- [ ] Plan any database migration and rollback before moving production data.

## Phase 4 — Staging and verification

- [x] Add automated CI for Python imports/tests and Worker JavaScript syntax.
- [x] Confirm queue-architecture CI passed on Python 3.12 and 3.13: 58 Board Monitor tests, 5 scanner Python tests, and 17 Worker JavaScript tests (80 distinct cases; four jobs green).
- [x] Test Worker queue-secret enforcement, deduplication, lease expiry, retry, bounded dead-letter metadata, and acknowledgement behavior in CI.
- [ ] Test QR and OTP login, 2FA, cancellation, /clearall, and scan results.
- [x] Test Board Monitor parsing with the fixed 👤 separator, archive deduplication, Basic/VIP quotas, and group/channel delivery permissions.
- [x] Add bounded FloodWait wait/retry tests for Public Link Scanner and keep Board Monitor connection/seed retries bounded.
- [ ] Verify real MTProto reconnection behavior on the staging host.
- [ ] Verify queues, archives, sessions, and database survive redeployment/restart.
- [x] Source audit confirms the unified Procfile starts the suite runtime only; Board Monitor does not poll or register a webhook.
- [ ] Verify the host actually uses the provided Procfile command and no second process is configured.

## Phase 5 — Cloudflare readiness

Only after all previous phases pass:
- [ ] Deploy the Board Monitor queue consumer and MTProto runtime to a persistent host with durable storage.
- [ ] Create new isolated Cloudflare KV/DO resources and replace the placeholder namespace ID.
- [ ] Configure Worker and GitHub Actions secrets.
- [ ] Deploy a staging Worker and register a separate staging bot webhook.
- [ ] Complete end-to-end staging tests and rollback rehearsal.
- [ ] Review production cutover plan before changing the live bot.

**Current status:** Integration code and source imports are in place, but the project is **not ready for Cloudflare deployment**. No production deployment, live webhook, or original repository has been changed.
