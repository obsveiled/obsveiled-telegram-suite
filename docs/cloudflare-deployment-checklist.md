# Cloudflare Deployment Checklist

Do not deploy until every required item below is complete.

## New resources

- [ ] Create a new KV namespace for `SCAN_STATE`; do not reuse the old production namespace.
- [ ] Replace the placeholder KV namespace ID in `wrangler.toml`.
- [ ] Deploy the new Worker with the `LoginState`, `UserState`, and `BoardMonitorQueue` Durable Object classes and migrations v1/v2.
- [ ] Confirm the new Worker has no production webhook configured yet.

Wrangler is configured with `keep_vars = true` so dashboard-managed non-secret variables are not silently removed during deploys. Keep the KV namespace ID and Durable Object migrations isolated to this new Worker.

## Queue transport

Board Monitor no longer exposes a public HTTP/FastAPI endpoint. The Worker writes incoming Board Monitor updates to the `BoardMonitorQueue` Durable Object. The Python runtime pulls and acknowledges them using outbound HTTPS requests.

- [ ] Generate a long random `BOARD_MONITOR_QUEUE_SECRET`.
- [ ] Set the same secret in the Worker secret store and Python host environment.
- [ ] Set Python `BOARD_MONITOR_QUEUE_URL` to the base HTTPS URL of the new Worker.
- [ ] Verify `/internal/queue/claim` and `/internal/queue/ack` reject missing/wrong secrets.
- [ ] Verify the queue survives a Python process restart and redelivers an unacknowledged lease.
- [ ] Review dead-letter records and queue capacity monitoring before production use.

## Worker secrets and variables

Secrets:
- [ ] `BOT_TOKEN` — staging bot token first.
- [ ] `TELEGRAM_WEBHOOK_SECRET`.
- [ ] `INTERNAL_SECRET`.
- [ ] `LOGIN_INPUT_KEY`.
- [ ] `GITHUB_PAT` with workflow-dispatch permission for the new private repository.
- [ ] `BOARD_MONITOR_QUEUE_SECRET`.

Variables:
- [ ] `GITHUB_REPO=obsveiled/obsveiled-telegram-suite`.

GitHub Actions secrets for the scan runner:
- [ ] `BOT_TOKEN` — same staging bot token.
- [ ] `TELEGRAM_API_ID`.
- [ ] `TELEGRAM_API_HASH`.
- [ ] `WORKER_INTERNAL_URL` — new Worker base URL.
- [ ] `WORKER_INTERNAL_SECRET` — same value as Worker `INTERNAL_SECRET`.
- [ ] `LOGIN_INPUT_KEY` — same encryption key as Worker.

## Webhook update types

When registering the staging webhook, include at least `message` and `callback_query` in `allowed_updates`. Add membership updates only if the final handlers require them.

## Staging verification

- [ ] Python queue consumer starts and successfully polls the Worker over HTTPS.
- [ ] Worker queue endpoints reject requests without the queue secret.
- [ ] Board Monitor update is enqueued, claimed, dispatched, and acknowledged.
- [ ] An unacknowledged update becomes available after lease expiry.
- [ ] Duplicate Telegram `update_id` values are not enqueued twice.
- [ ] Worker routes /start and Board Monitor callbacks correctly.
- [ ] /scan QR and /scan OTP remain functional.
- [ ] Scanner phone/OTP/2FA inputs are routed to the active scanner request only.
- [ ] /cancel and /clearall remain scoped to the requesting user.
- [ ] Board Monitor Request Board parsing still uses the 👤 separator.
- [ ] Basic is limited to 3 boards and cannot use group/channel destinations.
- [ ] VIP is limited to 15 boards and can use group/channel destinations.
- [ ] Owner-editable plan limits and message templates still work.
- [ ] Telethon worker reconnects and respects FloodWait.
- [ ] Database, archives, sessions, and pending FSM state survive a runtime restart.
- [ ] No second bot polling or webhook process exists.
- [ ] Observe memory usage on the selected free host; do not scale replicas without distributed listener coordination.

## Delivery and dead-letter semantics

The queue provides **at-least-once delivery**, not exactly-once processing. If Python completes a handler but crashes before acknowledging the lease, the same Telegram update can be dispatched again after lease expiry. Handlers that create externally visible effects must therefore be checked for idempotency before production cutover.

After 20 unsuccessful claims, an update is moved to the dead-letter list. To minimize retention of private Telegram message content, the dead-letter record stores only the update ID, attempt count, and move timestamp; it does **not** retain the original update payload and cannot be replayed from the dead-letter list. Treat this as a potentially lost update: inspect dead-letter counts during staging, investigate the handler failure, and do not claim zero-loss delivery. A future recovery workflow would need an explicitly approved retention/encryption design.

## Production cutover

Only after all staging checks pass:
- [ ] Confirm the production bot token and existing webhook ownership.
- [ ] Schedule a cutover with a rollback plan.
- [ ] Register the new Cloudflare Worker URL as the sole Telegram webhook.
- [ ] Verify both modules from a real Telegram account.
- [ ] Keep the old Public Link Scanner deployment and repository unchanged until rollback is no longer needed.

**Current status: not ready.**
