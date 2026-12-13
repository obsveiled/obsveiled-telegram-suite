# Migration Plan

## Phase 0 — Audit (current)

- [x] Confirm both source repositories exist and are accessible.
- [x] Create a new private integration repository.
- [ ] Audit current branches, workflows, deployment bindings, environment variable names, database assumptions, and test coverage.
- [ ] Identify the exact active production bot token/webhook owner without exposing token values.
- [ ] Confirm the current Board Monitor deployment/runtime and persistence location.
- [ ] Document all existing user-visible commands and callback formats.

## Phase 1 — Safe source import

- Import source code into this repository under clearly separated module directories or preserve a migration snapshot.
- Do not delete or modify either source repository.
- Remove all secrets, session files, local databases, backup folders, and production artifacts from imported content.
- Add automated tests and CI before changing runtime behavior.

## Phase 2 — Unified bot ingress

- Select one webhook ingress for the shared bot token.
- Route updates to module handlers without duplicate polling/webhook consumers.
- Preserve Public Link Scanner's QR/OTP, cancellation, and per-user scan state.
- Port Board Monitor's user-facing handlers to the unified router while keeping MTProto listener processes independent.

## Phase 3 — Shared management

- Define shared user identity and owner permissions.
- Preserve Board Monitor Basic/VIP limits and configurable benefits.
- Decide whether and how Public Link Scanner uses shared account records without changing its current access policy accidentally.
- Plan database migration and rollback before moving production data.

## Phase 4 — Staging and verification

- Run unit tests, import checks, webhook signature/secret checks, authorization tests, queue recovery tests, and migration tests.
- Test QR and OTP login, 2FA, cancellation, /clearall, scan results, Board Monitor request parsing using the 👤 separator, archive deduplication, VIP limits, and group/channel delivery.
- Verify MTProto reconnection and FloodWait handling.
- Verify that redeployment does not erase persistent queues or archives.

## Phase 5 — Cloudflare readiness

Only after all previous phases pass:
- Prepare a separate staging Worker and non-production bot token.
- Configure secrets and bindings through the Cloudflare dashboard or secure secret tooling.
- Validate webhook routing and internal worker authentication.
- Report explicitly when the project is ready for Cloudflare deployment.

**Current status:** Not ready for Cloudflare deployment. No production deployment has been changed by this repository setup.
