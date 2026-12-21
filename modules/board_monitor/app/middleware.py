"""Update known users' activity timestamps and enforce active Force Join rules."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject

from app.access_service import is_staff
from app.config import get_settings
from app.database import BotGroup, TelegramUser, get_session_factory
from app.force_join_service import get_missing_force_join_channels


def build_force_join_keyboard(missing_channels) -> InlineKeyboardMarkup:
    rows = []
    for rule in missing_channels:
        label = f"📢 Gabung {rule.title or rule.chat_ref}"
        if rule.invite_url:
            rows.append([InlineKeyboardButton(text=label, url=rule.invite_url)])
    rows.append([InlineKeyboardButton(text="✅ Saya Sudah Bergabung", callback_data="fj:check")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


class UserActivityMiddleware(BaseMiddleware):
    """Refresh profile and last-seen metadata for users already registered via /start."""

    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = getattr(event, "from_user", None)
        if user is not None:
            now = datetime.now(ZoneInfo(get_settings().timezone))
            factory = get_session_factory()
            async with factory() as session:
                record = await session.get(TelegramUser, user.id)
                # Do not create users here: /start owns first-use detection and wording.
                if record is not None:
                    last_seen = record.last_seen_at
                    if last_seen.tzinfo is None:
                        last_seen = last_seen.replace(tzinfo=ZoneInfo(get_settings().timezone))
                    profile_changed = (
                        record.username != user.username
                        or record.first_name != (user.first_name or "")
                        or record.last_name != (user.last_name or "")
                        or record.language_code != (user.language_code or "")
                    )
                    if profile_changed or (now - last_seen).total_seconds() >= 60:
                        record.username = user.username
                        record.first_name = user.first_name or ""
                        record.last_name = user.last_name or ""
                        record.language_code = user.language_code or ""
                        record.last_seen_at = now
                        await session.commit()
        chat = getattr(event, "chat", None)
        if chat is None and isinstance(event, CallbackQuery) and event.message is not None:
            chat = event.message.chat
        if chat is not None and getattr(chat, "type", None) in ("group", "supergroup"):
            try:
                now_grp = datetime.now(ZoneInfo(get_settings().timezone))
                factory = get_session_factory()
                async with factory() as session:
                    grp = await session.get(BotGroup, chat.id)
                    title = getattr(chat, "title", None) or ""
                    if grp is None:
                        session.add(BotGroup(
                            chat_id=chat.id,
                            title=title[:255],
                            chat_type=chat.type,
                            is_active=True,
                            last_seen_at=now_grp,
                        ))
                        await session.commit()
                    else:
                        last = grp.last_seen_at
                        if last.tzinfo is None:
                            last = last.replace(tzinfo=ZoneInfo(get_settings().timezone))
                        if grp.title != title[:255] or not grp.is_active or (now_grp - last).total_seconds() >= 300:
                            grp.title = title[:255]
                            grp.chat_type = chat.type
                            grp.is_active = True
                            grp.last_seen_at = now_grp
                            await session.commit()
            except Exception:
                pass
        return await handler(event, data)


class ForceJoinMiddleware(BaseMiddleware):
    """Block non-staff private-chat users until they join all active Force Join chats."""

    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)

        # Determine chat type and allow the verification callback to pass through.
        if isinstance(event, CallbackQuery):
            if (event.data or "") == "fj:check":
                return await handler(event, data)
            if event.message is None or event.message.chat.type != "private":
                return await handler(event, data)
            bot = event.bot or data.get("bot")
        elif isinstance(event, Message):
            if event.chat.type != "private":
                return await handler(event, data)
            bot = event.bot or data.get("bot")
        else:
            return await handler(event, data)

        if bot is None:
            return await handler(event, data)

        factory = get_session_factory()
        async with factory() as session:
            if await is_staff(session, user.id):
                return await handler(event, data)
            missing = await get_missing_force_join_channels(bot, session, user.id)

        if not missing:
            return await handler(event, data)

        lines = [
            "<b>🔒 Wajib Bergabung</b>",
            "",
            "Untuk menggunakan bot ini, silakan bergabung ke channel/grup berikut terlebih dahulu:",
        ]
        for rule in missing:
            display = rule.title or rule.chat_ref
            if rule.invite_url:
                lines.append(f"• {display}")
            else:
                lines.append(f"• {display} ({rule.chat_ref})")
        lines.append("\nSetelah bergabung, tekan tombol <b>✅ Saya Sudah Bergabung</b> di bawah.")
        text = "\n".join(lines)
        markup = build_force_join_keyboard(missing)

        if isinstance(event, CallbackQuery):
            await event.answer("Silakan gabung channel/grup wajib terlebih dahulu.", show_alert=True)
            if event.message is not None:
                try:
                    await event.message.edit_text(text, parse_mode="HTML", reply_markup=markup)
                except Exception:
                    await event.message.answer(text, parse_mode="HTML", reply_markup=markup)
        else:
            await event.answer(text, parse_mode="HTML", reply_markup=markup)
        return None
