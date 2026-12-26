"""Group text recap (/rekap), per-board recap/reset settings (brecap:*), and Owner Master Excel."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import select

from app.access_service import is_owner
from app.database import (
    BoardNotificationRoute,
    NotificationDestination,
    RequestBoard,
    get_session_factory,
)
from app.handlers.ui import render_callback, short_label, styled_button
from app.request_board.export_service import (
    WIB,
    build_board_excel_bytes,
    build_group_recap_text,
    build_master_excel_bytes,
    safe_excel_filename,
)

router = Router(name="board_recap")
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class RecapTimeStates(StatesGroup):
    waiting_time = State()


async def _boards_for_group(session, chat_id: int) -> list[RequestBoard]:
    dests = list((await session.scalars(
        select(NotificationDestination).where(
            NotificationDestination.chat_id == chat_id,
            NotificationDestination.is_active.is_(True),
        )
    )).all())
    if not dests:
        return []
    dest_ids = [d.id for d in dests]
    owner_ids = {d.owner_id for d in dests}
    routed_board_ids = set((await session.scalars(
        select(BoardNotificationRoute.board_id).where(
            BoardNotificationRoute.target_type == "destination",
            BoardNotificationRoute.destination_id.in_(dest_ids),
        )
    )).all())

    # Boards explicitly routed to this group, OR boards owned by the group owner with no custom route
    all_owner_boards = list((await session.scalars(
        select(RequestBoard).where(RequestBoard.owner_id.in_(owner_ids))
    )).all())
    custom_board_ids = set((await session.scalars(
        select(BoardNotificationRoute.board_id).where(
            BoardNotificationRoute.board_id.in_([b.id for b in all_owner_boards])
        )
    )).all()) if all_owner_boards else set()

    return [
        b for b in all_owner_boards
        if b.id in routed_board_ids or b.id not in custom_board_ids
    ]


async def _is_group_admin_or_owner(bot, chat_id: int, user_id: int) -> bool:
    if is_owner(user_id):
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        status = member.status.value if hasattr(member.status, "value") else str(member.status)
        return status in {"creator", "administrator"}
    except Exception:
        return False


def _recap_page_markup(board_id: int, page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    nav: list[InlineKeyboardButton] = []
    if page > 1:
        nav.append(styled_button("⬅️ Prev", callback_data=f"grprekap:{board_id}:{page - 1}"))
    if page < total_pages:
        nav.append(styled_button("Next ➡️", callback_data=f"grprekap:{board_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([styled_button("🔄 Refresh", callback_data=f"grprekap:{board_id}:{page}", style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------------------------------------------------------------------------
# Public Group Command: /rekap (ALL members, text-only!)
# ---------------------------------------------------------------------------

@router.message(Command("rekap"))
async def cmd_group_rekap(message: Message) -> None:
    factory = get_session_factory()
    async with factory() as session:
        if message.chat.type == "private":
            if message.from_user is None:
                return
            boards = list((await session.scalars(
                select(RequestBoard).where(RequestBoard.owner_id == message.from_user.id)
                .order_by(RequestBoard.id.desc())
            )).all())
        else:
            boards = await _boards_for_group(session, message.chat.id)

        if not boards:
            await message.answer("Belum ada board yang terhubung ke grup ini.")
            return
        if len(boards) == 1:
            text, page, total_pages = await build_group_recap_text(session, boards[0], page=1, page_size=5)
            await message.answer(
                text,
                parse_mode="HTML",
                reply_markup=_recap_page_markup(boards[0].id, page, total_pages),
            )
            return

    kb_rows = [
        [styled_button(f"📚 {short_label(b.source_name, 22)}", callback_data=f"grprekap:{b.id}:1", style="primary")]
        for b in boards[:10]
    ]
    await message.answer(
        "<b>📚 Pilih Board untuk Lihat Rekap</b>\n<i>Semua member dapat melihat rekap teks di bawah:</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )


@router.callback_query(F.data.startswith("grprekap:"))
async def cb_group_rekap(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("Navigasi tidak valid.", show_alert=True)
        return
    board_id, page = int(parts[1]), int(parts[2])
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        text, cur_page, total_pages = await build_group_recap_text(session, board, page=page, page_size=5)
    markup = _recap_page_markup(board_id, cur_page, total_pages)
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=markup)
        except Exception:
            await callback.message.answer(text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


# ---------------------------------------------------------------------------
# Group Admin Command: /rekap_setting
# ---------------------------------------------------------------------------

@router.message(Command("rekap_setting"))
async def cmd_group_rekap_setting(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type == "private":
        await message.answer("Di chat pribadi, atur rekap lewat <b>Board Monitor → Detail Board → Pengaturan Rekap</b>.", parse_mode="HTML")
        return
    allowed = await _is_group_admin_or_owner(message.bot, message.chat.id, message.from_user.id)
    if not allowed:
        await message.answer("Hanya admin grup atau owner bot yang bisa mengubah pengaturan rekap.")
        return
    factory = get_session_factory()
    async with factory() as session:
        boards = await _boards_for_group(session, message.chat.id)
    if not boards:
        await message.answer("Belum ada board yang terhubung ke grup ini.")
        return
    if len(boards) == 1:
        text, markup = await _build_recap_settings_view(boards[0].id)
        await message.answer(text, parse_mode="HTML", reply_markup=markup)
        return
    kb_rows = [
        [styled_button(f"⚙️ {short_label(b.source_name, 22)}", callback_data=f"brecap:view:{b.id}", style="primary")]
        for b in boards[:10]
    ]
    kb_rows.append([styled_button("↩ Menu Utama", callback_data="suite:home")])
    await message.answer(
        "<b>⚙️ Pilih Board untuk Atur Rekap & Reset Chat</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )


# ---------------------------------------------------------------------------
# Per-board Recap & Chat Reset Panel (brecap:*)
# ---------------------------------------------------------------------------

async def _build_recap_settings_view(board_id: int) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            return (
                "Board tidak ditemukan.",
                InlineKeyboardMarkup(inline_keyboard=[
                    [styled_button("↩ Daftar Board", callback_data="board_list")]
                ]),
            )
        name = html.escape(board.source_name or "Request Board")
        daily_on = bool(board.daily_recap_enabled)
        recap_time = board.daily_recap_time or "21:00"
        reset_days = board.chat_reset_days
        cutoff_str = (
            board.chat_reset_cutoff.astimezone(WIB).strftime("%d-%m-%Y %H:%M WIB")
            if board.chat_reset_cutoff is not None
            else "Belum pernah direset"
        )
    reset_label = f"Setiap {reset_days} hari" if reset_days else "Mati"
    text = (
        f"<b>📊 Pengaturan Rekap — {name}</b>\n\n"
        f"Rekap Harian: <b>{'🟢 Aktif' if daily_on else '⏸ Nonaktif'}</b>\n"
        f"Jam Kirim Harian: <b>{recap_time} WIB</b>\n"
        f"Auto-Reset Chat: <b>{reset_label}</b>\n"
        f"Reset Chat Terakhir: <i>{cutoff_str}</i>\n\n"
        "<i>Reset rekap hanya membersihkan tampilan di chat/grup — "
        "semua data di database & spreadsheet tetap aman.</i>"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            styled_button(
                "⏸ Matikan Rekap Harian" if daily_on else "▶️ Aktifkan Rekap Harian",
                callback_data=f"brecap:toggle:{board_id}",
                style=None if daily_on else "success",
            ),
        ],
        [
            styled_button("🕐 Atur Jam (WIB)", callback_data=f"brecap:time_menu:{board_id}", style="primary"),
            styled_button("🧹 Auto-Reset Chat", callback_data=f"brecap:reset_menu:{board_id}"),
        ],
        [
            styled_button("🧹 Reset Rekap Chat Sekarang", callback_data=f"brecap:reset_now:{board_id}", style="danger"),
        ],
        [
            styled_button("📤 Export Excel Board Ini", callback_data=f"brecap:xlsx:{board_id}", style="success"),
        ],
        [
            styled_button("↩ Detail Board", callback_data=f"board_view:{board_id}"),
        ],
    ])
    return text, markup


async def _can_edit_board(callback: CallbackQuery, board: RequestBoard) -> bool:
    if callback.message is None:
        return False
    if callback.message.chat.type == "private":
        return board.owner_id == callback.from_user.id or is_owner(callback.from_user.id)
    return await _is_group_admin_or_owner(callback.bot, callback.message.chat.id, callback.from_user.id)


@router.callback_query(F.data.startswith("brecap:view:"))
async def cb_brecap_view(callback: CallbackQuery, state: FSMContext) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    await state.clear()
    text, markup = await _build_recap_settings_view(int(raw_id))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("brecap:toggle:"))
async def cb_brecap_toggle(callback: CallbackQuery) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not await _can_edit_board(callback, board):
            await callback.answer("Khusus admin grup atau owner.", show_alert=True)
            return
        board.daily_recap_enabled = not board.daily_recap_enabled
        state_lbl = "diaktifkan" if board.daily_recap_enabled else "dinonaktifkan"
        await session.commit()
    text, markup = await _build_recap_settings_view(board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer(f"Rekap harian {state_lbl}.")


@router.callback_query(F.data.startswith("brecap:time_menu:"))
async def cb_brecap_time_menu(callback: CallbackQuery) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    times = ["08:00", "12:00", "18:00", "20:00", "21:00", "22:00"]
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [styled_button(t, callback_data=f"brecap:set_time:{board_id}:{t}") for t in times[:3]],
        [styled_button(t, callback_data=f"brecap:set_time:{board_id}:{t}") for t in times[3:]],
        [styled_button("⌨️ Ketik Jam Custom", callback_data=f"brecap:custom_time:{board_id}", style="primary")],
        [styled_button("↩ Kembali", callback_data=f"brecap:view:{board_id}")],
    ])
    await render_callback(
        callback,
        "<b>🕐 Pilih Jam Kirim Rekap Harian (WIB)</b>",
        parse_mode="HTML",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("brecap:set_time:"))
async def cb_brecap_set_time(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":", 3)
    if len(parts) != 4 or not parts[2].isdigit() or not _HHMM_RE.match(parts[3]):
        await callback.answer("Format jam tidak valid.", show_alert=True)
        return
    board_id, hhmm = int(parts[2]), parts[3]
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not await _can_edit_board(callback, board):
            await callback.answer("Khusus admin grup atau owner.", show_alert=True)
            return
        board.daily_recap_time = hhmm
        board.daily_recap_enabled = True
        await session.commit()
    text, markup = await _build_recap_settings_view(board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer(f"Jam rekap diatur ke {hhmm} WIB.")


@router.callback_query(F.data.startswith("brecap:custom_time:"))
async def cb_brecap_custom_time(callback: CallbackQuery, state: FSMContext) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    await state.set_state(RecapTimeStates.waiting_time)
    await state.update_data(recap_board_id=int(raw_id))
    await render_callback(
        callback,
        "Kirim jam rekap harian dalam format <code>HH:MM</code> (WIB), contoh: <code>21:30</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [styled_button("↩ Batal", callback_data=f"brecap:view:{raw_id}")],
        ]),
    )
    await callback.answer()


@router.message(RecapTimeStates.waiting_time)
async def handle_recap_custom_time(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    if raw.startswith("/"):
        await state.clear()
        return
    if not _HHMM_RE.match(raw):
        await message.answer("Format salah. Gunakan <code>HH:MM</code> (contoh: <code>21:30</code>).", parse_mode="HTML")
        return
    data = await state.get_data()
    board_id = data.get("recap_board_id")
    await state.clear()
    if not isinstance(board_id, int):
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            return
        board.daily_recap_time = raw
        board.daily_recap_enabled = True
        await session.commit()
    text, markup = await _build_recap_settings_view(board_id)
    await message.answer(f"✅ Jam rekap harian diatur ke <b>{raw} WIB</b>.", parse_mode="HTML")
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data.startswith("brecap:reset_menu:"))
async def cb_brecap_reset_menu(callback: CallbackQuery) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            styled_button("Mati", callback_data=f"brecap:set_reset:{board_id}:0"),
            styled_button("3 Hari", callback_data=f"brecap:set_reset:{board_id}:3"),
            styled_button("7 Hari", callback_data=f"brecap:set_reset:{board_id}:7"),
        ],
        [
            styled_button("14 Hari", callback_data=f"brecap:set_reset:{board_id}:14"),
            styled_button("30 Hari", callback_data=f"brecap:set_reset:{board_id}:30"),
        ],
        [styled_button("↩ Kembali", callback_data=f"brecap:view:{board_id}")],
    ])
    await render_callback(
        callback,
        "<b>🧹 Auto-Reset Rekap Chat</b>\n\n"
        "<i>Hanya membersihkan tampilan rekap di chat/grup secara berkala. "
        "Data di database & spreadsheet tetap utuh.</i>",
        parse_mode="HTML",
        reply_markup=markup,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("brecap:set_reset:"))
async def cb_brecap_set_reset(callback: CallbackQuery) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id, days = int(parts[2]), int(parts[3])
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not await _can_edit_board(callback, board):
            await callback.answer("Khusus admin grup atau owner.", show_alert=True)
            return
        board.chat_reset_days = days if days > 0 else None
        if days > 0 and board.chat_reset_cutoff is None:
            board.chat_reset_cutoff = datetime.now(timezone.utc)
        await session.commit()
    text, markup = await _build_recap_settings_view(board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Auto-reset dimatikan." if days == 0 else f"Auto-reset setiap {days} hari aktif.")


@router.callback_query(F.data.startswith("brecap:reset_now:"))
async def cb_brecap_reset_now(callback: CallbackQuery) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not await _can_edit_board(callback, board):
            await callback.answer("Khusus admin grup atau owner.", show_alert=True)
            return
        board.chat_reset_cutoff = datetime.now(timezone.utc)
        await session.commit()
    text, markup = await _build_recap_settings_view(board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Rekap chat direset! Data di database & spreadsheet tetap aman.", show_alert=True)


@router.callback_query(F.data.startswith("brecap:xlsx:"))
async def cb_brecap_xlsx(callback: CallbackQuery) -> None:
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        xlsx_bytes, total = await build_board_excel_bytes(session, board)
        fname = safe_excel_filename(board.source_name, "rekap")
        name = board.source_name or "Request Board"
    if callback.message is not None:
        await callback.message.answer_document(
            BufferedInputFile(xlsx_bytes, filename=fname),
            caption=f"<b>📊 Excel — {html.escape(name)}</b>\nTotal arsip: <b>{total} request</b>",
            parse_mode="HTML",
        )
    await callback.answer("File Excel dikirim.")


# ---------------------------------------------------------------------------
# Owner Master Multi-Tab Excel (ALL boards in 1 workbook)
# ---------------------------------------------------------------------------

@router.callback_query(F.data == "owner:master_xlsx")
async def cb_owner_master_xlsx(callback: CallbackQuery) -> None:
    if not is_owner(callback.from_user.id):
        await callback.answer("Khusus Owner.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        xlsx_bytes = await build_master_excel_bytes(session)
    today = datetime.now(WIB).strftime("%Y-%m-%d")
    if callback.message is not None:
        await callback.message.answer_document(
            BufferedInputFile(xlsx_bytes, filename=f"Master_Rekap_Boards_{today}.xlsx"),
            caption=(
                "<b>📊 Master Spreadsheet Semua Board</b>\n"
                "Tiap board dipisah menjadi tab sheet tersendiri.\n"
                "<i>Semua histori aman (tidak ikut terhapus oleh reset chat).</i>"
            ),
            parse_mode="HTML",
        )
    await callback.answer("Master Excel dikirim.")
