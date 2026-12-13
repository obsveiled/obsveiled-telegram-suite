"""Update known users' activity timestamps without storing message contents."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from app.config import get_settings
from app.database import TelegramUser, get_session_factory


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
        return await handler(event, data)
