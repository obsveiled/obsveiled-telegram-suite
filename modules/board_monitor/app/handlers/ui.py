"""Shared Telegram UI helpers: delete-and-resend, styled buttons, fast sendMessageDraft streaming."""
from __future__ import annotations

import asyncio
import html
import logging
import random
import re
from typing import Any

import aiohttp
from aiogram import Bot
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")
_VALID_STYLES = {"primary", "success", "danger"}


def short_label(raw: str | None, max_len: int = 20) -> str:
    """Shorten a display title cleanly for compact mobile button rows."""
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return "Tanpa Nama"
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)].rstrip() + "…"


def styled_button(
    text: str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    style: str | None = None,
) -> InlineKeyboardButton:
    """Build an InlineKeyboardButton with optional Bot API 9.4 `style` (safe fallback)."""
    kwargs: dict[str, Any] = {"text": text}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if style in _VALID_STYLES:
        try:
            return InlineKeyboardButton(**kwargs, style=style)
        except Exception:
            pass
    return InlineKeyboardButton(**kwargs)


def _plain_preview_text(raw_text: str, parse_mode: str | None) -> str:
    """Strip HTML tags for smooth intermediate draft frames (no broken tags)."""
    if parse_mode and parse_mode.upper() == "HTML":
        return html.unescape(_TAG_RE.sub("", raw_text)).strip()
    return raw_text.strip()


async def stream_draft_preview(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    parse_mode: str | None = "HTML",
    steps: int = 3,
    step_delay: float = 0.16,
) -> bool:
    """Animate progressive text reveal in DM using Bot API 9.5 `sendMessageDraft`.

    Fails silently if unsupported, not a private chat, or rate-limited so navigation never breaks.
    """
    if chat_id <= 0:
        return False
    token = getattr(bot, "token", None)
    if not token:
        return False
    preview = _plain_preview_text(text, parse_mode)
    if len(preview) < 12:
        return False
    # Cap draft length slightly for fast, snappy reveals
    target = preview[:1200]
    draft_id = random.randint(1, 2_147_483_647)
    api_url = f"https://api.telegram.org/bot{token}/sendMessageDraft"

    fractions = [i / steps for i in range(1, steps)]
    frames = []
    for frac in fractions:
        cut = max(4, int(len(target) * frac))
        # Try to snap cleanly to whitespace boundary
        space = target.find(" ", cut)
        if space != -1 and space - cut < 20:
            cut = space
        chunk = target[:cut].rstrip()
        if chunk and chunk not in frames:
            frames.append(chunk)
    if not frames:
        return False

    timeout = aiohttp.ClientTimeout(total=1.5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for idx, frame in enumerate(frames):
                async with session.post(
                    api_url,
                    json={"chat_id": chat_id, "draft_id": draft_id, "text": frame},
                ) as resp:
                    if resp.status != 200:
                        return False
                    data = await resp.json(content_type=None)
                    if not data.get("ok"):
                        return False
                if idx < len(frames) - 1:
                    await asyncio.sleep(step_delay)
            await asyncio.sleep(step_delay)
        return True
    except Exception:
        return False


async def render_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "HTML",
    *,
    animate: bool = True,
) -> None:
    """Delete previous menu bubble, play fast DM draft reveal, then send fresh final message."""
    message = callback.message
    if message is None:
        return
    try:
        await message.delete()
    except Exception:
        pass
    if animate and message.chat.type == "private" and message.bot is not None:
        try:
            await stream_draft_preview(
                message.bot,
                message.chat.id,
                text,
                parse_mode=parse_mode,
            )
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
