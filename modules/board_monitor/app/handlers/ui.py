"""Shared Telegram UI rendering helpers to avoid stacking chat bubbles."""
from __future__ import annotations

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup


async def render_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
) -> None:
    """Edit the triggering message in place, or replace it if editing fails."""
    message = callback.message
    if message is None:
        return
    try:
        await message.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
        return
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
    try:
        await message.delete()
    except Exception:
        pass
    await message.answer(text, parse_mode=parse_mode, reply_markup=reply_markup)
