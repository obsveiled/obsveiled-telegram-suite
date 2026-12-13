# Cloudflare Deployment Checklist

Do not deploy until every required item below is complete.

## New resources

- [ ] Create a new KV namespace for `SCAN_STATE`; do not reuse the old production namespace.
- [ ] Replace the placeholder KV namespace ID in `wrangler.toml`.
- [ ] Create/deploy the new Worker with the `LoginState` and `UserState` Durable Object classes and migrations.
- [ ] Confirm the new Worker has no production webhook configured yet.

Wrangler is configured with `keep_vars = true` so dashboard-managed non-secret variables are not silently removed during deploys. Keep the KV namespace ID and Durable Object migrations isolated to this new Worker.

## Board Monitor transport security gate

The current Worker-to-FastAPI adapter is a push request. Configure `BOARD_MONITOR_WEBHOOK_URL` only when it points to a trusted HTTPS origin with a valid certificate. Do not use a raw public HTTP address or assume an internal-secret header encrypts the payload.

Silly Development's free Python server currently exposes an address and port without providing HTTPS for that server endpoint. It is therefore **not compatible with the current push adapter as-is**. Before using it, either provide a trusted HTTPS origin or implement and test a pull-based queue where the Python process retrieves updates from Cloudflare over outbound HTTPS.

## Worker secrets and variables

Secrets:
- [ ] `BOT_TOKEN` — staging bot token first.
- [ ] `TELEGRAM_WEBHOOK_SECRET`.
- [ ] `INTERNAL_SECRET`.
- [ ] `LOGIN_INPUT_KEY`.
- [ ] `GITHUB_PAT` with workflow-dispatch permission for the new private repository.
- [ ] `BOARD_MONITOR_INTERNAL_SECRET`.

Variables:
- [ ] `GITHUB_REPO=obsveiled/obsveiled-telegram-suite`.
- [ ] `BOARD_MONITOR_WEBHOOK_URL=https://<private-board-monitor-host>/internal/telegram/update`.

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

- [ ] Board Monitor adapter health endpoint responds.
- [ ] Board Monitor adapter rejects requests without the internal secret.
- [ ] Worker forwards /start and Board Monitor callbacks correctly.
- [ ] /scan QR and /scan OTP remain functional.
- [ ] Scanner phone/OTP/2FA inputs are routed to the active scanner request only.
- [ ] /cancel and /clearall remain scoped to the requesting user.
- [ ] Board Monitor Request Board parsing still uses the 👤 separator.
- [ ] Basic is limited to 3 boards and cannot use group/channel destinations.
- [ ] VIP is limited to 15 boards and can use group/channel destinations.
- [ ] Owner-editable plan limits and message templates still work.
- [ ] Telethon worker reconnects and respects FloodWait.
- [ ] Database, archives, sessions, and pending state survive a runtime restart.
- [ ] No second bot polling or webhook process exists.

## Production cutover

Only after all staging checks pass:
- [ ] Confirm the production bot token and existing webhook ownership.
- [ ] Schedule a cutover with a rollback plan.
- [ ] Register the new Cloudflare Worker URL as the sole Telegram webhook.
- [ ] Verify both modules from a real Telegram account.
- [ ] Keep the old Public Link Scanner deployment and repository unchanged until rollback is no longer needed.

**Current status: not ready.**
