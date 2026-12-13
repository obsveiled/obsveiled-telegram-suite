# Integration Decisions

| Decision | Agreed behavior |
|---|---|
| Main bot | One Telegram bot for Public Link Scanner + Board Monitor |
| Public Link Scanner | Included in the new suite; current source repository and production deployment remain preserved during migration |
| Board Monitor | Included in the new suite; preserve its existing feature set and Basic/VIP rules |
| Username Scanner | Excluded; remains a separate bot/repository on FadeHost |
| New repository | obsveiled/obsveiled-telegram-suite, private |
| Original repositories | Never delete, overwrite, archive, or repurpose |
| Cloudflare | Do not deploy until audit, integration, staging, and verification are complete |
| Background runtime | Persistent Python/Telethon worker remains separate from Cloudflare Worker edge code |
| Webhook ingress | One Cloudflare Worker webhook; Board Monitor receives forwarded updates through its private adapter; no second poller |

## Pending decisions before staging

1. **Main bot identity:** decide whether the suite will reuse the existing Public Link Scanner bot token or use a newly created Telegram bot. Do not change the production webhook until decided.
2. **Board Monitor host:** choose a persistent Python host with durable database/session storage. It must run the private webhook adapter and Telethon listener continuously.
3. **Database strategy:** initially preserve the scanner's KV/DO state and Board Monitor's SQLAlchemy database separately. Design shared user/membership storage only after the unified webhook is tested.
4. **Production cutover:** define a maintenance window and rollback procedure before moving the live bot token/webhook.
