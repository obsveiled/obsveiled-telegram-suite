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
