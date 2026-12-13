"""Public /start handler with database-backed user metadata and editable wording."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy import select

from app.config import get_settings
from app.handlers.menu import _menu_keyboard
from app.database import TelegramUser, get_session_factory
from app.plan_service import get_effective_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="start")


def _weekday_name(value: datetime) -> str:
    names = (
        "Senin", "Selasa", "Rabu", "Kamis",
        "Jumat", "Sabtu", "Minggu",
    )
    return names[value.weekday()]


@router.message(CommandStart())
async def handle_start(message: Message) -> None:
    if message.chat.type != "private":
        await message.answer("Untuk mulai menggunakan bot, buka chat pribadi bot lalu kirim /start.")
        return
    telegram_user = message.from_user
    if telegram_user is None:
        return

    now = datetime.now(ZoneInfo(get_settings().timezone))
    factory = get_session_factory()
    async with factory() as session:
        await ensure_default_templates(session)
        record = await session.get(TelegramUser, telegram_user.id)
        is_new_user = record is None
        if record is None:
            record = TelegramUser(
                telegram_id=telegram_user.id,
                username=telegram_user.username,
                first_name=telegram_user.first_name or "",
                last_name=telegram_user.last_name or "",
                language_code=telegram_user.language_code or "",
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(record)
        else:
            record.username = telegram_user.username
            record.first_name = telegram_user.first_name or ""
            record.last_name = telegram_user.last_name or ""
            record.language_code = telegram_user.language_code or ""
            record.last_seen_at = now
        await session.commit()

        first_seen = record.first_seen_at
        if first_seen.tzinfo is None:
            first_seen = first_seen.replace(tzinfo=ZoneInfo(get_settings().timezone))
        full_name = " ".join(
            part for part in (telegram_user.first_name, telegram_user.last_name) if part
        )
        template_key = "start" if is_new_user else "start_returning"
        plan_name = await get_effective_plan(session, telegram_user.id)
        context = {
            "ID": telegram_user.id,
            "NAME": telegram_user.first_name or "",
            "SURNAME": telegram_user.last_name or "",
            "NAMESURNAME": full_name,
            "LANG": telegram_user.language_code or "",
            "DATE": first_seen.strftime("%d-%m-%Y"),
            "TIME": first_seen.strftime("%H:%M:%S"),
            "WEEKDAY": _weekday_name(first_seen),
            "USERNAME": telegram_user.username or "",
            "PLAN": plan_name.capitalize(),
            "GROUPNAME": "",
        }
        text = await render_message(session, template_key, context)
        menu_text = await render_message(session, "main_menu", context)

    await message.answer(text, parse_mode=ParseMode.HTML)
    await message.answer(menu_text, parse_mode=ParseMode.HTML, reply_markup=_menu_keyboard())
