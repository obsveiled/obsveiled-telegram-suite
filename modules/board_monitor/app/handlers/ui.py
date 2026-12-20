"""Shared Telegram UI rendering helpers: delete previous menu and send fresh."""
from __future__ import annotations

from aiogram.types import CallbackQuery, InlineKeyboardMarkup


async def render_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
) -> None:
    """Delete the previous menu bubble and send a fresh one at the bottom."""
    message = callback.message
    if message is None:
        return
    try:
        await message.delete()
    except Exception:
        pass
    try:
        await message.answer(
            text,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except Exception:
        try:
            await message.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
        except Exception:
            pass
