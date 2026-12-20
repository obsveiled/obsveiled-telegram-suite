"""User-facing Request Board registration and archive access."""
from __future__ import annotations

import re
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import delete, func, or_, select

from app.database import BoardNotificationRoute, MonitoringIdentity, NotificationDestination, RequestBoard, RequestEntry, get_session_factory
from app.handlers.ui import render_callback, short_label, styled_button
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="request_boards")
PUBLIC_LINK = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]+)/([0-9]+)")
PRIVATE_LINK = re.compile(r"(?:https?://)?t\.me/c/([0-9]+)/([0-9]+)")


def _format_board_link(chat_id: int, message_id: int, chat_username: str | None = None) -> str:
    """Build a user-friendly Telegram deep link instead of showing raw chat/board IDs."""
    if chat_username:
        clean = chat_username.lstrip("@")
        return f"https://t.me/{clean}/{message_id}"
    raw = str(chat_id)
    internal = raw[4:] if raw.startswith("-100") else str(abs(chat_id))
    return f"https://t.me/c/{internal}/{message_id}"


class AddBoard(StatesGroup):
    waiting_for_link = State()
    waiting_for_identity = State()


class DeleteRequestState(StatesGroup):
    waiting_for_number = State()


@router.message(Command("add_board"))
async def start_add_board(message: Message, state: FSMContext) -> None:
    if message.chat.type != "private":
        await message.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.")
        return
    await state.clear()
    await state.set_state(AddBoard.waiting_for_link)
    await message.answer(
        "📌 <b>Tambah Request Board</b>\n"
        "Kirim link pesan MasterPoll yang ingin dipantau.\n\n"
        "Contoh link publik: <code>https://t.me/nama_grup/123</code>\n"
        "Contoh link privat: <code>https://t.me/c/123456789/123</code>\n\n"
        "Pilih akun monitoring yang sudah bergabung dan dapat membaca sumber tersebut.",
        parse_mode="HTML",
    )


@router.message(AddBoard.waiting_for_link)
async def receive_board_link(message: Message, state: FSMContext) -> None:
    user = message.from_user
    if message.chat.type != "private":
        await state.clear()
        await message.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.")
        return
    if user is None or not message.text:
        await message.answer("Kirim link pesan sebagai teks.")
        return

    value = message.text.strip()
    private = PRIVATE_LINK.search(value)
    public = PUBLIC_LINK.search(value)
    if private:
        internal_chat_id, raw_message_id = private.groups()
        chat_id = int(f"-100{internal_chat_id}")
        message_id = int(raw_message_id)
        source_name = f"Private source {internal_chat_id}"
        chat_username = None
    elif public:
        username, raw_message_id = public.groups()
        message_id = int(raw_message_id)
        try:
            chat = await message.bot.get_chat(f"@{username}")
        except Exception:
            await message.answer(
                "Aku belum bisa mengenali sumber publik itu. Pastikan link benar dan sumbernya publik."
            )
            return
        chat_id = chat.id
        source_name = chat.title or f"@{username}"
        chat_username = username
    else:
        await message.answer("Format link belum dikenali. Kirim link pesan Telegram yang valid.")
        return

    factory = get_session_factory()
    async with factory() as session:
        plan_name = await get_effective_plan(session, user.id)
        plan = await get_plan(session, plan_name)
        if not plan.request_board:
            await state.clear()
            await message.answer(f"Request Board belum diaktifkan untuk paket {plan_name.upper()}.")
            return
        existing = await session.scalar(select(RequestBoard).where(
            RequestBoard.owner_id == user.id,
            RequestBoard.chat_id == chat_id,
            RequestBoard.message_id == message_id,
        ))
        if existing is not None and existing.is_active:
            await state.clear()
            await message.answer(f"Board tersebut sudah aktif dengan ID <code>{existing.id}</code>.", parse_mode="HTML")
            return
        active_count = await session.scalar(select(func.count()).select_from(RequestBoard).where(
            RequestBoard.owner_id == user.id,
            RequestBoard.is_active.is_(True),
        ))
        if active_count >= plan.max_boards:
            await ensure_default_templates(session)
            limit_text = await render_message(session, "usage_limit", {
                "PLAN": plan_name.upper(),
                "CURRENT_COUNT": active_count,
                "USAGE_LIMIT": plan.max_boards,
            })
            await state.clear()
            await message.answer(limit_text, parse_mode="HTML")
            return
        identities = list((await session.scalars(select(MonitoringIdentity).where(
            MonitoringIdentity.is_active.is_(True),
            or_(
                MonitoringIdentity.identity_type == "system",
                MonitoringIdentity.owner_id == user.id,
            ),
        ).order_by(MonitoringIdentity.id))).all())

    if not identities:
        await state.clear()
        await message.answer("⚠️ Belum ada akun monitoring yang aktif.\n\n"

"Hubungkan akun Telegram pribadi dengan /connect_telegram, atau minta Owner mengaktifkan worker melalui /owner_dashboard.")
        return

    await state.update_data(
        board_chat_id=chat_id,
        board_message_id=message_id,
        board_source_name=source_name,
        board_chat_username=chat_username,
    )
    await state.set_state(AddBoard.waiting_for_identity)
    rows = []
    for identity in identities:
        if identity.identity_type == "system":
            label = f"🖥 System ({identity.account_name or identity.label})"
        else:
            acc = identity.account_name or "Akun pribadi"
            uname = f" (@{identity.account_username})" if identity.account_username else ""
            label = f"👤 {acc}{uname}"
        rows.append([InlineKeyboardButton(
            text=label,
            callback_data=f"board_identity:{identity.id}",
        )])
    rows.append([InlineKeyboardButton(text="✖️ Batal", callback_data="board_identity:cancel")])
    await message.answer(
        "Pilih akun Telegram yang akan memantau Request Board ini:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(AddBoard.waiting_for_identity, F.data.startswith("board_identity:"))
async def choose_board_identity(callback: CallbackQuery, state: FSMContext) -> None:
    user = callback.from_user
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.", show_alert=True)
        await state.clear()
        return
    action = (callback.data or "").split(":", 1)[1]
    if action == "cancel":
        await state.clear()
        await callback.answer("Dibatalkan.")
        if callback.message:
            await render_callback(callback, "Penambahan Request Board dibatalkan.", parse_mode=None)
        return
    if not action.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    data = await state.get_data()
    chat_id = data.get("board_chat_id")
    message_id = data.get("board_message_id")
    source_name = data.get("board_source_name")
    chat_username = data.get("board_chat_username")
    if not isinstance(chat_id, int) or not isinstance(message_id, int) or not isinstance(source_name, str):
        await state.clear()
        await callback.answer("Sesi penambahan berakhir. Ulangi /add_board.", show_alert=True)
        return

    factory = get_session_factory()
    async with factory() as session:
        identity = await session.get(MonitoringIdentity, int(action))
        if identity is None or not identity.is_active or not (
            identity.identity_type == "system"
            or (identity.identity_type == "user" and identity.owner_id == user.id)
        ):
            await callback.answer("Akun monitoring tidak tersedia.", show_alert=True)
            return
        plan_name = await get_effective_plan(session, user.id)
        plan = await get_plan(session, plan_name)
        if not plan.request_board:
            await state.clear()
            await callback.answer("Fitur Request Board tidak aktif untuk paketmu.", show_alert=True)
            return
        existing = await session.scalar(select(RequestBoard).where(
            RequestBoard.owner_id == user.id,
            RequestBoard.chat_id == chat_id,
            RequestBoard.message_id == message_id,
        ))
        if existing is not None and existing.is_active:
            await state.clear()
            await callback.answer(f"Board sudah aktif dengan ID {existing.id}.", show_alert=True)
            return
        active_count = await session.scalar(select(func.count()).select_from(RequestBoard).where(
            RequestBoard.owner_id == user.id,
            RequestBoard.is_active.is_(True),
        ))
        if active_count >= plan.max_boards:
            await ensure_default_templates(session)
            limit_text = await render_message(session, "usage_limit", {
                "PLAN": plan_name.upper(),
                "CURRENT_COUNT": active_count,
                "USAGE_LIMIT": plan.max_boards,
            })
            await state.clear()
            if callback.message:
                await render_callback(callback, limit_text, parse_mode="HTML")
            await callback.answer()
            return
        reactivated = False
        if existing is not None:
            # Resume from a fresh baseline so entries created while disabled
            # are not incorrectly reported as newly received requests.
            existing.is_active = True
            existing.source_name = source_name
            existing.chat_username = chat_username
            existing.monitoring_identity = identity.label
            existing.last_snapshot_json = "[]"
            existing.last_snapshot_at = None
            existing.last_gap_detected = False
            board = existing
            reactivated = True
        else:
            board = RequestBoard(
                owner_id=user.id,
                chat_id=chat_id,
                message_id=message_id,
                source_name=source_name,
                chat_username=chat_username,
                monitoring_identity=identity.label,
            )
            session.add(board)
        await session.commit()
        await session.refresh(board)
        await ensure_default_templates(session)
        confirmation = await render_message(session, "board_added", {
            "BOARD_NAME": source_name,
            "BOARD_ID": board.id,
            "MESSAGE_ID": message_id,
            "MONITORING_ACCOUNT": "System" if identity.identity_type == "system" else "Akun pribadi",
        })

    await state.clear()
    if callback.message:
        suffix = (
            "\n\nBoard diaktifkan kembali. Snapshot awal baru akan diambil; "
            "perubahan selama masa nonaktif tidak diarsipkan."
            if reactivated else
            "\n\nWorker akan mengambil snapshot awal lalu memantau perubahan berikutnya."
        )
        await render_callback(callback, 
            confirmation + suffix,
            parse_mode="HTML",
        )
    await callback.answer("Board diaktifkan kembali." if reactivated else "Board ditambahkan.")
    
async def _get_user_plan(session, user_id: int):
    plan_name = await get_effective_plan(session, user_id)
    plan = await get_plan(session, plan_name)
    return plan_name, plan

@router.message(Command("my_boards"))
async def list_my_boards(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.")
        return
    text, markup = await _build_boards_view(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)


async def _build_boards_view(
    owner_id: int, page: int = 1, page_size: int = 5
) -> tuple[str, InlineKeyboardMarkup]:
    page = max(1, page)
    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, owner_id)
        boards = list((await session.scalars(
            select(RequestBoard).where(RequestBoard.owner_id == owner_id)
            .order_by(RequestBoard.id.desc())
        )).all())
        allowed_ids = set()
        if plan.request_board and plan.max_boards > 0:
            allowed_ids = set((await session.scalars(
                select(RequestBoard.id)
                .where(
                    RequestBoard.owner_id == owner_id,
                    RequestBoard.is_active.is_(True),
                )
                .order_by(RequestBoard.id)
                .limit(plan.max_boards)
            )).all())
        if not boards:
            return (
                "Kamu belum memiliki Request Board.",
                InlineKeyboardMarkup(inline_keyboard=[
                    [styled_button("➕ Tambah Board", callback_data="board_add:start", style="success")],
                    [styled_button("↩ Kembali", callback_data="menu:boards")],
                ]),
            )
        total = len(boards)
        total_pages = max(1, (total + page_size - 1) // page_size)
        if page > total_pages:
            page = total_pages
        slice_boards = boards[(page - 1) * page_size : page * page_size]
        kb_rows: list[list[InlineKeyboardButton]] = []
        for board in slice_boards:
            count = await session.scalar(select(func.count()).select_from(RequestEntry).where(
                RequestEntry.board_id == board.id
            ))
            if not board.is_active:
                icon = "⏸"
            elif not plan.request_board or board.id not in allowed_ids:
                icon = "⏸"
            else:
                icon = "🟢"
            label = short_label(board.source_name or "Request Board", max_len=20)
            kb_rows.append([
                styled_button(
                    f"{icon} {label} · {count} req",
                    callback_data=f"board_view:{board.id}",
                )
            ])
    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(styled_button("⬅️ Prev", callback_data=f"board_list_p:{page - 1}"))
    if page < total_pages:
        nav_row.append(styled_button("Next ➡️", callback_data=f"board_list_p:{page + 1}"))
    if nav_row:
        kb_rows.append(nav_row)
    kb_rows.append([
        styled_button("➕ Tambah Board", callback_data="board_add:start", style="success"),
        styled_button("📥 Scan Semua", callback_data="board_rescan_all", style="primary"),
    ])
    kb_rows.append([
        styled_button("↩ Kembali", callback_data="menu:boards"),
    ])
    page_note = f" (Hal {page}/{total_pages})" if total_pages > 1 else ""
    text = (
        f"<b>📌 Request Board Kamu ({plan_name.upper()})</b>{page_note}\n"
        f"Total board: <b>{total}</b>\n\n"
        "<i>Pilih salah satu board untuk lihat arsip, scan ulang, nonaktifkan, atau hapus:</i>"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


async def _build_board_detail_view(
    owner_id: int, board_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != owner_id:
            return (
                "Board tidak ditemukan.",
                InlineKeyboardMarkup(inline_keyboard=[
                    [styled_button("↩ Daftar Board", callback_data="board_list")]
                ]),
            )
        _, plan = await _get_user_plan(session, owner_id)
        count = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board.id
        ))
        deleted_count = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board.id,
            RequestEntry.is_deleted.is_(True),
        ))
        if not board.is_active:
            status = "⏸ Nonaktif"
        elif not plan.request_board:
            status = "⏸ Fitur tidak aktif di paket"
        else:
            status = "🟢 Aktif dipantau"
        link = _format_board_link(board.chat_id, board.message_id, board.chat_username)
        akun = "System" if board.monitoring_identity == "system" else "Pribadi"
        name = board.source_name or "Request Board"
        is_active = board.is_active
        routes = list((await session.scalars(
            select(BoardNotificationRoute).where(BoardNotificationRoute.board_id == board.id)
        )).all())
        route_labels: list[str] = []
        if routes:
            if any(r.target_type == "dm" for r in routes):
                route_labels.append("DM Bot")
            dest_ids = [r.destination_id for r in routes if r.target_type == "destination" and r.destination_id is not None]
            if dest_ids:
                dest_objs = list((await session.scalars(
                    select(NotificationDestination).where(NotificationDestination.id.in_(dest_ids))
                )).all())
                route_labels.extend(short_label(d.chat_title, 18) for d in dest_objs)
    route_str = ", ".join(route_labels) if route_labels else "Default Board Monitor"
    del_line = f" ({deleted_count} hilang dari board)" if deleted_count else ""
    text = (
        f"<b>📌 {html.escape(name)}</b>\n\n"
        f"Status: {status}\n"
        f"Arsip: <b>{count} request</b>{del_line}\n"
        f"Akun pemantau: <b>{akun}</b>\n"
        f"Tujuan notif: <b>{html.escape(route_str)}</b>"
    )
    kb_rows = [
        [
            styled_button("🔗 Buka Board", url=link),
            styled_button("📍 Tujuan Notif", callback_data=f"bdest:view:{board_id}", style="primary"),
        ],
        [
            styled_button(f"📚 Arsip ({count})", callback_data=f"board_arch:{board_id}:1", style="primary"),
            styled_button("📥 Scan Ulang", callback_data=f"board_rescan:{board_id}", style="primary"),
        ],
        [
            styled_button(
                "⏸ Nonaktifkan" if is_active else "▶️ Aktifkan",
                callback_data=f"board_off:{board_id}" if is_active else f"board_on:{board_id}",
                style=None if is_active else "success",
            ),
            styled_button("🗑 Hapus", callback_data=f"board_del_ask:{board_id}", style="danger"),
        ],
        [styled_button("📊 Rekap & Excel Board", callback_data=f"brecap:view:{board_id}", style="success")],
        [styled_button("↩ Daftar Board", callback_data="board_list")],
    ]
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


async def _build_archive_view(
    owner_id: int, board_id: int, page: int, page_size: int = 5
) -> tuple[str, InlineKeyboardMarkup | None]:
    page = max(1, page)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != owner_id:
            return "Board tidak ditemukan.", None
        total = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board_id
        ))
        total_pages = max(1, (total + page_size - 1) // page_size)
        if page > total_pages:
            page = total_pages
        entries = list((await session.scalars(
            select(RequestEntry).where(RequestEntry.board_id == board_id)
            .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            .offset((page - 1) * page_size).limit(page_size)
        )).all())
        link = _format_board_link(board.chat_id, board.message_id, board.chat_username)
    if not entries:
        return (
            f"<b>📚 Arsip {html.escape(board.source_name or 'Request Board')}</b>\n"
            f"<a href=\"{link}\">Buka Board</a>\n\nBelum ada request yang tersimpan.",
            InlineKeyboardMarkup(inline_keyboard=[[
                styled_button("↩ Detail Board", callback_data=f"board_view:{board_id}")
            ]]),
        )
    lines = [
        f"<b>📚 Arsip {html.escape(board.source_name or 'Request Board')}</b> "
        f"— halaman {page}/{total_pages}\n"
        f"<a href=\"{link}\">Buka Board</a> · Total arsip: {total}\n"
    ]
    for index, entry in enumerate(entries, start=(page - 1) * page_size + 1):
        warning = " ⚠️" if not entry.continuity_confirmed else ""
        deleted_badge = " · ⚠️ <b>Hilang dari board</b>" if getattr(entry, "is_deleted", False) else ""
        lines.append(
            f"<b>#{index}{warning}</b> · {entry.captured_at.strftime('%d-%m-%Y %H:%M')}{deleted_badge}\n"
            f"<blockquote>{html.escape(entry.entry_text[:1200])}</blockquote>"
        )
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Sebelumnya", callback_data=f"board_arch:{board_id}:{page - 1}"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Selanjutnya ➡️", callback_data=f"board_arch:{board_id}:{page + 1}"))
    kb_rows = []
    if nav_row:
        kb_rows.append(nav_row)
    kb_rows.append([
        InlineKeyboardButton(text="🗑 Hapus #", callback_data=f"board_del_req:{board_id}:{page}"),
        InlineKeyboardButton(text="🧹 Hapus Semua", callback_data=f"board_clear_ask:{board_id}"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text="📥 Scan Ulang", callback_data=f"board_rescan:{board_id}"),
        InlineKeyboardButton(text="🔄 Refresh", callback_data=f"board_arch:{board_id}:{page}"),
        styled_button("↩ Detail Board", callback_data=f"board_view:{board_id}"),
    ])
    return "\n\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.callback_query(F.data == "board_list")
async def cb_board_list(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("board_list_p:"))
async def cb_board_list_page(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_page = (callback.data or "").split(":", 1)[1]
    page = int(raw_page) if raw_page.isdigit() else 1
    text, markup = await _build_boards_view(callback.from_user.id, page=page)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("board_view:"))
async def cb_board_view(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    text, markup = await _build_board_detail_view(callback.from_user.id, int(raw_id))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("board_arch:"))
async def cb_board_archive(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("Navigasi tidak valid.", show_alert=True)
        return
    text, markup = await _build_archive_view(callback.from_user.id, int(parts[1]), int(parts[2]))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("board_recheck:"))
async def cb_board_recheck(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not board.is_active:
            await callback.answer("Board sedang nonaktif.", show_alert=True)
            return
        board.last_snapshot_at = None
        board.last_snapshot_json = "[]"
        await session.commit()
    await callback.answer("Scan ulang penuh dijadwalkan! Semua request di board akan dimasukkan ke arsip.", show_alert=True)
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data.startswith("board_rescan:"))
async def cb_board_rescan(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if not board.is_active:
            await callback.answer("Aktifkan board dulu sebelum scan ulang.", show_alert=True)
            return
        board.last_snapshot_at = None
        board.last_snapshot_json = "[]"
        await session.commit()
    await callback.answer(
        "Scan ulang penuh dijadwalkan! Worker akan memasukkan semua request yang ada di board (tanpa duplikat).",
        show_alert=True,
    )
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data == "board_rescan_all")
async def cb_board_rescan_all(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    factory = get_session_factory()
    count = 0
    async with factory() as session:
        boards = list((await session.scalars(
            select(RequestBoard).where(
                RequestBoard.owner_id == callback.from_user.id,
                RequestBoard.is_active.is_(True),
            )
        )).all())
        for board in boards:
            board.last_snapshot_at = None
            board.last_snapshot_json = "[]"
            count += 1
        await session.commit()
    if count == 0:
        await callback.answer("Tidak ada board aktif untuk di-scan ulang.", show_alert=True)
        return
    await callback.answer(
        f"Scan ulang penuh dijadwalkan untuk {count} board aktif! Worker akan memasukkan semua request yang ada.",
        show_alert=True,
    )
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data.startswith("board_on:"))
async def cb_board_on(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        board.is_active = True
        board.last_snapshot_at = None
        board.last_snapshot_json = "[]"
        await session.commit()
    await callback.answer("Board diaktifkan & dijadwalkan scan ulang penuh.")
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data.startswith("board_del_ask:"))
async def cb_board_del_ask(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        name = board.source_name or "Request Board"
        count = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board.id
        ))
    await render_callback(
        callback,
        f"Hapus board <b>{html.escape(name)}</b> beserta <b>{count}</b> arsip request di dalamnya?\n"
        "<i>Tindakan ini tidak bisa dibatalkan.</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="🗑 Ya, Hapus Board", callback_data=f"board_del:{raw_id}"),
                InlineKeyboardButton(text="↩ Batal", callback_data="board_list"),
            ]
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("board_del:"))
async def cb_board_del(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        await session.delete(board)
        await session.commit()
    await callback.answer("Board & arsipnya dihapus.")
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data.startswith("board_off:"))
async def cb_board_off(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(raw_id))
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        board.is_active = False
        await session.commit()
    await callback.answer("Board dinonaktifkan. Arsip lama tetap tersimpan.")
    text, markup = await _build_boards_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("board_archive"))
async def show_board_archive(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) not in {2, 3} or not parts[1].isdigit() or (
        len(parts) == 3 and not parts[2].isdigit()
    ):
        await message.answer(
            "Format: <code>/board_archive ID_BOARD [HALAMAN]</code>\n"
            "Atau buka /my_boards lalu klik tombol Arsip.",
            parse_mode="HTML",
        )
        return
    board_id = int(parts[1])
    page = max(1, int(parts[2])) if len(parts) == 3 else 1
    text, markup = await _build_archive_view(message.from_user.id, board_id, page)
    await message.answer(text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)


@router.message(Command("remove_board"))
async def remove_board(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengelolaan Request Board hanya dapat dilakukan melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/remove_board ID_BOARD</code>", parse_mode="HTML")
        return
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, int(parts[1]))
        if board is None or board.owner_id != message.from_user.id:
            await message.answer("Board tidak ditemukan.")
            return
        board.is_active = False
        await session.commit()
    await message.answer("⏸ Board dinonaktifkan. Arsip lama tetap tersimpan.")


@router.callback_query(F.data == "board_add:start")
async def cb_start_add_board(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AddBoard.waiting_for_link)
    await render_callback(
        callback,
        "📌 <b>Tambah Request Board</b>\n"
        "Kirim link pesan MasterPoll yang ingin dipantau.\n\n"
        "Contoh link publik: <code>https://t.me/nama_grup/123</code>\n"
        "Contoh link privat: <code>https://t.me/c/123456789/123</code>\n\n"
        "Kirim /cancel untuk batal.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩ Kembali", callback_data="menu:boards")
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("board_del_req:"))
async def cb_board_delete_request_start(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id, page = int(parts[1]), int(parts[2])
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        total = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board_id
        ))
    if not total:
        await callback.answer("Belum ada request di arsip ini.", show_alert=True)
        return
    await state.set_state(DeleteRequestState.waiting_for_number)
    await state.update_data(del_board_id=board_id, del_page=page)
    await render_callback(
        callback,
        f"<b>🗑 Hapus Request</b>\n\n"
        f"Kirim nomor urut request yang ingin dihapus (<code>1</code> sampai <code>{total}</code>).\n"
        f"Kirim /cancel untuk batal.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="↩ Batal", callback_data=f"board_arch:{board_id}:{page}")
        ]]),
    )
    await callback.answer()


@router.message(DeleteRequestState.waiting_for_number)
async def receive_delete_request_number(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await state.clear()
        return
    data = await state.get_data()
    board_id = data.get("del_board_id")
    page = data.get("del_page", 1)
    if not isinstance(board_id, int):
        await state.clear()
        return
    raw = (message.text or "").strip().lstrip("#")
    if raw.lower() == "/cancel":
        await state.clear()
        text, markup = await _build_archive_view(message.from_user.id, board_id, page)
        await message.answer(text, parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True)
        return
    if not raw.isdigit() or int(raw) < 1:
        await message.answer("Kirim angka nomor request yang valid (contoh: <code>1</code>), atau /cancel.", parse_mode="HTML")
        return
    num = int(raw)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != message.from_user.id:
            await state.clear()
            await message.answer("Board tidak ditemukan.")
            return
        entry = await session.scalar(
            select(RequestEntry).where(RequestEntry.board_id == board_id)
            .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            .offset(num - 1).limit(1)
        )
        if entry is None:
            await message.answer(f"Request nomor <b>#{num}</b> tidak ditemukan.", parse_mode="HTML")
            return
        await session.delete(entry)
        await session.commit()
    await state.clear()
    text, markup = await _build_archive_view(message.from_user.id, board_id, page)
    await message.answer(
        f"✅ Request <b>#{num}</b> berhasil dihapus.\n\n{text}",
        parse_mode="HTML", reply_markup=markup, disable_web_page_preview=True,
    )


@router.callback_query(F.data.startswith("board_clear_ask:"))
async def cb_board_clear_ask(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        total = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board_id
        ))
    if not total:
        await callback.answer("Arsip sudah kosong.", show_alert=True)
        return
    await render_callback(
        callback,
        f"<b>🧹 Hapus Semua Request</b>\n\n"
        f"Yakin ingin menghapus <b>{total}</b> request dari arsip board "
        f"<b>{html.escape(board.source_name or 'Request Board')}</b>?\n"
        "<i>Board tetap aktif dipantau dan request lama yang masih di board tidak akan di-list ulang.</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Ya, Hapus Semua", callback_data=f"board_clear_ok:{board_id}"),
            InlineKeyboardButton(text="❌ Batal", callback_data=f"board_arch:{board_id}:1"),
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("board_clear_ok:"))
async def cb_board_clear_confirm(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 1)[1]
    if not raw_id.isdigit():
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        result = await session.execute(delete(RequestEntry).where(RequestEntry.board_id == board_id))
        await session.commit()
        deleted = result.rowcount or 0
    await callback.answer(f"{deleted} request dihapus.")
    text, markup = await _build_archive_view(callback.from_user.id, board_id, 1)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("delete_request"))
async def cmd_delete_request(message: Message) -> None:
    if message.from_user is None or message.chat.type != "private":
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].lstrip("#").isdigit():
        await message.answer("Format: <code>/delete_request ID_BOARD NOMOR</code>", parse_mode="HTML")
        return
    board_id = int(parts[1])
    num = int(parts[2].lstrip("#"))
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != message.from_user.id:
            await message.answer("Board tidak ditemukan.")
            return
        entry = await session.scalar(
            select(RequestEntry).where(RequestEntry.board_id == board_id)
            .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            .offset(num - 1).limit(1)
        )
        if entry is None:
            await message.answer(f"Request nomor <b>#{num}</b> tidak ditemukan.", parse_mode="HTML")
            return
        await session.delete(entry)
        await session.commit()
    await message.answer(f"✅ Request <b>#{num}</b> berhasil dihapus.", parse_mode="HTML")
