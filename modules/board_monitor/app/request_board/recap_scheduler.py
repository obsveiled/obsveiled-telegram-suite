"""Scheduled daily text recap, weekly/monthly per-board .xlsx exports, and chat-only reset loop."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.types import BufferedInputFile, InlineKeyboardMarkup
from sqlalchemy import select

from app.database import (
    BoardNotificationRoute,
    NotificationDestination,
    RequestBoard,
    UserNotificationPreference,
    get_session_factory,
)
from app.handlers.ui import styled_button
from app.request_board.export_service import (
    build_board_excel_bytes,
    build_daily_recap_text,
    safe_excel_filename,
)

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")


async def _resolve_board_targets(session, board: RequestBoard) -> tuple[bool, list[int]]:
    """Return (send_dm, [chat_ids]) for a specific board."""
    routes = list((await session.scalars(
        select(BoardNotificationRoute).where(BoardNotificationRoute.board_id == board.id)
    )).all())
    if routes:
        send_dm = any(r.target_type == "dm" for r in routes)
        dest_ids = [
            r.destination_id
            for r in routes
            if r.target_type == "destination" and r.destination_id is not None
        ]
        chat_ids: list[int] = []
        if dest_ids:
            dests = list((await session.scalars(
                select(NotificationDestination).where(
                    NotificationDestination.id.in_(dest_ids),
                    NotificationDestination.owner_id == board.owner_id,
                    NotificationDestination.is_active.is_(True),
                )
            )).all())
            chat_ids = [d.chat_id for d in dests]
        return send_dm, chat_ids

    pref = await session.get(UserNotificationPreference, board.owner_id)
    mode = (pref.board_delivery_mode if pref is not None else "dm_only") or "dm_only"
    send_dm = mode in {"both", "dm_only"}
    chat_ids = []
    if mode in {"both", "group_only"}:
        dests = list((await session.scalars(
            select(NotificationDestination).where(
                NotificationDestination.owner_id == board.owner_id,
                NotificationDestination.is_active.is_(True),
                NotificationDestination.module.in_(("request_board", "all")),
            )
        )).all())
        chat_ids = [d.chat_id for d in dests]
    return send_dm, chat_ids


async def _send_text_to_board_targets(
    bot: Bot, session, board: RequestBoard, text: str, markup: InlineKeyboardMarkup | None = None
) -> None:
    send_dm, chat_ids = await _resolve_board_targets(session, board)
    if send_dm:
        try:
            await bot.send_message(board.owner_id, text, parse_mode=ParseMode.HTML, reply_markup=markup)
        except Exception as exc:
            logger.warning("Daily recap DM failed (board_id=%s): %s", board.id, type(exc).__name__)
    for cid in chat_ids:
        try:
            await bot.send_message(cid, text, parse_mode=ParseMode.HTML, reply_markup=markup)
        except Exception as exc:
            logger.warning("Daily recap group failed (board_id=%s, chat_id=%s): %s", board.id, cid, type(exc).__name__)


async def _send_document_to_board_targets(
    bot: Bot,
    session,
    board: RequestBoard,
    file_bytes: bytes,
    filename: str,
    caption: str,
) -> None:
    send_dm, chat_ids = await _resolve_board_targets(session, board)
    if send_dm:
        try:
            await bot.send_document(
                board.owner_id,
                BufferedInputFile(file_bytes, filename=filename),
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning("Board XLSX DM failed (board_id=%s): %s", board.id, type(exc).__name__)
    for cid in chat_ids:
        try:
            await bot.send_document(
                cid,
                BufferedInputFile(file_bytes, filename=filename),
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning("Board XLSX group failed (board_id=%s, chat_id=%s): %s", board.id, cid, type(exc).__name__)


async def board_recap_scheduler(bot: Bot) -> None:
    """Periodic WIB scheduler for daily text recap, weekly/monthly .xlsx, and auto chat-reset."""
    while True:
        try:
            now_wib = datetime.now(WIB)
            now_utc = datetime.now(timezone.utc)
            today_str = now_wib.strftime("%Y-%m-%d")
            month_str = now_wib.strftime("%Y-%m")
            hhmm = now_wib.strftime("%H:%M")

            factory = get_session_factory()
            async with factory() as session:
                boards = list((await session.scalars(
                    select(RequestBoard).where(RequestBoard.is_active.is_(True))
                )).all())
                for board in boards:
                    # 1. Auto chat-only reset (DB & spreadsheet rows stay 100% untouched)
                    if board.chat_reset_days and board.chat_reset_days > 0:
                        ref = board.chat_reset_cutoff
                        if ref is None:
                            board.chat_reset_cutoff = now_utc
                            await session.commit()
                        else:
                            if ref.tzinfo is None:
                                ref = ref.replace(tzinfo=timezone.utc)
                            if (now_utc - ref) >= timedelta(days=board.chat_reset_days):
                                board.chat_reset_cutoff = now_utc
                                await session.commit()

                    # 2. Daily text recap at configured WIB HH:MM
                    if (
                        board.daily_recap_enabled
                        and (board.daily_recap_time or "21:00") == hhmm
                        and board.daily_recap_last_sent != today_str
                    ):
                        text, _ = await build_daily_recap_text(session, board, today_str)
                        markup = InlineKeyboardMarkup(inline_keyboard=[[
                            styled_button("📚 Lihat Rekap", callback_data=f"grprekap:{board.id}:1", style="primary"),
                        ]])
                        await _send_text_to_board_targets(bot, session, board, text, markup)
                        board.daily_recap_last_sent = today_str
                        await session.commit()

                    # 3. Weekly separate .xlsx per board (Mondays 09:00 WIB)
                    if (
                        now_wib.weekday() == 0
                        and hhmm == "09:00"
                        and board.weekly_recap_last_sent != today_str
                    ):
                        since = now_utc - timedelta(days=7)
                        xlsx_bytes, total = await build_board_excel_bytes(session, board, since=since)
                        fname = safe_excel_filename(board.source_name, f"mingguan_{today_str}")
                        caption = (
                            f"<b>📊 Rekap Mingguan — {board.source_name or 'Request Board'}</b>\n"
                            f"Periode: 7 hari terakhir · Total: <b>{total} request</b>"
                        )
                        await _send_document_to_board_targets(bot, session, board, xlsx_bytes, fname, caption)
                        board.weekly_recap_last_sent = today_str
                        await session.commit()

                    # 4. Monthly separate .xlsx per board (1st of month 09:00 WIB)
                    if (
                        now_wib.day == 1
                        and hhmm == "09:00"
                        and board.monthly_recap_last_sent != month_str
                    ):
                        since = now_utc - timedelta(days=31)
                        xlsx_bytes, total = await build_board_excel_bytes(session, board, since=since)
                        fname = safe_excel_filename(board.source_name, f"bulanan_{month_str}")
                        caption = (
                            f"<b>📊 Rekap Bulanan — {board.source_name or 'Request Board'}</b>\n"
                            f"Periode: 1 bulan terakhir · Total: <b>{total} request</b>"
                        )
                        await _send_document_to_board_targets(bot, session, board, xlsx_bytes, fname, caption)
                        board.monthly_recap_last_sent = month_str
                        await session.commit()
        except Exception:
            logger.exception("board_recap_scheduler cycle error")
        await asyncio.sleep(45)
