# Group & Channel Manager

The unified bot exposes **🗂 Group & Channel Manager** in its private-chat home menu. The shortcut command is `/gcm` (also `/group_channel_manager`).

## Behavior

- Uses only the requesting user's own connected Telegram account.
- Reads the account's joined dialogs through Telethon.
- Shows basic groups and supergroups under **Groups**, and broadcast channels under **Channels**.
- Shows regular-member dialogs only. Dialogs where the account is creator or has admin rights are intentionally excluded.
- Lists are alphabetically sorted and paginated (8 items per page).
- Selecting an item opens a detail view; the user must confirm Leave explicitly.
- Before leaving, the runtime re-reads the account's dialogs and revalidates that the target is still a regular-member group/channel.
- Leave is one item at a time. There is no bulk-leave action.
- After a successful leave, the user can refresh the category list.

## Account and runtime requirements

1. The user connects their own account with `/connect_telegram`.
2. The unified Python runtime must be running with `API_ID`, `API_HASH`, and `SESSION_ENCRYPTION_KEY` configured.
3. Telegram sessions remain encrypted at rest. The module opens a short-lived Telethon client for each list or leave operation and disconnects it afterward.
4. No Cloudflare-only implementation is possible for these MTProto account operations. Cloudflare continues to handle the bot update ingress; Python/Telethon performs the account operation.

## Safety and limitations

- All commands and callbacks are restricted to private bot chats.
- Database lookup and session decryption are scoped to the callback user's Telegram ID.
- The target is revalidated immediately before leaving; stale buttons cannot target an arbitrary chat that is not in the current member list.
- Telegram may impose FloodWait delays. The bot reports the requested wait and does not retry aggressively.
- The module does not display admin/owner memberships, leave chats automatically, or process bulk selections.
- Real-account end-to-end testing must be completed with the staging bot before enabling this feature in production.
