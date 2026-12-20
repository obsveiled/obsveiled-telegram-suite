"""User-facing Request Board registration and archive access."""
from __future__ import annotations
from app.plan_service import get_effective_plan, get_plan

import re
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from app.database import MonitoringIdentity, RequestBoard, RequestEntry, get_session_factory
from app.handlers.ui import render_callback
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="request_boards")
PUBLIC_LINK = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]+)/([0-9]+)")
PRIVATE_LINK = re.compile(r"(?:https?://)?t\.me/c/([0-9]+)/([0-9]+)")


class AddBoard(StatesGroup):
    waiting_for_link = State()
    waiting_for_identity = State()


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
    )
    await state.set_state(AddBoard.waiting_for_identity)
    rows = []
    for identity in identities:
        label = "🖥 System" if identity.identity_type == "system" else "👤 Akun pribadi"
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
    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, message.from_user.id)
        boards = list((await session.scalars(
            select(RequestBoard).where(RequestBoard.owner_id == message.from_user.id)
            .order_by(RequestBoard.id.desc())
        )).all())
        allowed_ids = set()
        if plan.request_board and plan.max_boards > 0:
            allowed_ids = set((await session.scalars(
                select(RequestBoard.id)
                .where(
                    RequestBoard.owner_id == message.from_user.id,
                    RequestBoard.is_active.is_(True),
                )
                .order_by(RequestBoard.id)
                .limit(plan.max_boards)
            )).all())
        rows = []
        for board in boards:
            count = await session.scalar(select(func.count()).select_from(RequestEntry).where(
                RequestEntry.board_id == board.id
            ))
            if not board.is_active:
                status = "⏸ Nonaktif"
            elif not plan.request_board:
                status = "⏸ Fitur tidak aktif di paket"
            elif board.id not in allowed_ids:
                status = f"⏸ Di luar kuota {plan.max_boards} board"
            else:
                status = "🟢 Aktif dipantau"
            rows.append(
                f"• <b>{html.escape(board.source_name or 'Request Board')}</b> — ID <code>{board.id}</code>\n"
                f"  {status} · {count} request diarsipkan · "
                f"Akun: {'System' if board.monitoring_identity == 'system' else 'Pribadi'}"
            )
    if not rows:
        await message.answer("Kamu belum memiliki Request Board. Gunakan /add_board untuk menambahkan.")
        return
    await message.answer(
        f"<b>Request Board kamu ({plan_name.upper()})</b>\n\n" + "\n\n".join(rows),
        parse_mode="HTML",
    )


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
            "Format: <code>/board_archive ID_BOARD [HALAMAN]</code>",
            parse_mode="HTML",
        )
        return
    board_id = int(parts[1])
    page = max(1, int(parts[2])) if len(parts) == 3 else 1
    page_size = 10
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != message.from_user.id:
            await message.answer("Board tidak ditemukan.")
            return
        total = await session.scalar(select(func.count()).select_from(RequestEntry).where(
            RequestEntry.board_id == board_id
        ))
        entries = list((await session.scalars(
            select(RequestEntry).where(RequestEntry.board_id == board_id)
            .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            .offset((page - 1) * page_size).limit(page_size)
        )).all())
    if not entries:
        await message.answer("Belum ada request yang tersimpan pada halaman ini.")
        return
    lines = [
        f"<b>📚 Arsip {html.escape(board.source_name or 'Request Board')}</b> "
        f"— halaman {page}\n"
        f"Total arsip: {total}\n"
    ]
    for index, entry in enumerate(entries, start=(page - 1) * page_size + 1):
        warning = " ⚠️" if not entry.continuity_confirmed else ""
        lines.append(
            f"<b>#{index}{warning}</b> · {entry.captured_at.strftime('%d-%m-%Y %H:%M')}\n"
            f"<blockquote>{html.escape(entry.entry_text[:1200])}</blockquote>"
        )
    total_pages = max(1, (total + page_size - 1) // page_size)
    lines.append(f"Halaman {page}/{total_pages}. Halaman berikutnya: /board_archive {board_id} {page + 1}")
    await message.answer("\n\n".join(lines), parse_mode="HTML")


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
