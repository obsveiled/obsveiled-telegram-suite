"""Broadcast handler for Owner & Admin targeting all users or a specific rank."""
from __future__ import annotations

import asyncio
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.access_service import RANK_LABELS, is_staff, list_user_ids_by_rank
from app.database import BotGroup, BroadcastLog, NotificationDestination, get_session_factory
from app.handlers.ui import render_callback

logger = logging.getLogger("board_monitor.broadcast")
router = Router(name="owner_broadcast")


class BroadcastState(StatesGroup):
    waiting_for_content = State()
    waiting_for_confirm = State()


BC_LABELS = {
    **RANK_LABELS,
    "groups": "Semua Grup Bot",
    "all_with_groups": "Semua (DM + Grup)",
}


async def _list_group_chat_ids(session) -> list[int]:
    from sqlalchemy import select
    ids: set[int] = set()
    grp_rows = (await session.scalars(select(BotGroup.chat_id).where(BotGroup.is_active.is_(True)))).all()
    ids.update(grp_rows)
    dest_rows = (await session.scalars(
        select(NotificationDestination.chat_id).where(
            NotificationDestination.is_active.is_(True),
            NotificationDestination.chat_type.in_(("group", "supergroup")),
        )
    )).all()
    ids.update(dest_rows)
    return sorted(ids)


async def _resolve_recipients(session, target: str) -> list[int]:
    if target == "groups":
        return await _list_group_chat_ids(session)
    if target == "all_with_groups":
        users = await list_user_ids_by_rank(session, "all")
        groups = await _list_group_chat_ids(session)
        return list(dict.fromkeys([*users, *groups]))
    return await list_user_ids_by_rank(session, target)


def _target_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌐 Semua (DM + Grup)", callback_data="bc:target:all_with_groups")],
        [
            InlineKeyboardButton(text="💬 Semua DM User", callback_data="bc:target:all"),
            InlineKeyboardButton(text="👥 Semua Grup Bot", callback_data="bc:target:groups"),
        ],
        [
            InlineKeyboardButton(text="👤 Basic", callback_data="bc:target:basic"),
            InlineKeyboardButton(text="💎 VIP", callback_data="bc:target:vip"),
        ],
        [
            InlineKeyboardButton(text="🛡 Admin", callback_data="bc:target:admin"),
            InlineKeyboardButton(text="👑 Owner", callback_data="bc:target:owner"),
        ],
        [InlineKeyboardButton(text="↩ Batal / Panel", callback_data="bc:cancel")],
    ])


def _confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📢 Kirim Broadcast", callback_data="bc:send"),
            InlineKeyboardButton(text="❌ Batal", callback_data="bc:cancel"),
        ]
    ])


async def _ensure_staff(user_id: int | None) -> bool:
    if user_id is None:
        return False
    factory = get_session_factory()
    async with factory() as session:
        return await is_staff(session, user_id)


@router.message(Command("owner_broadcast"))
async def open_broadcast_cmd(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Broadcast hanya dapat digunakan melalui chat pribadi.")
        return
    await state.clear()
    await message.answer(
        "<b>📢 Broadcast Pesan</b>\n\n"
        "Pilih target penerima broadcast (semua pengguna atau berdasarkan rank):",
        parse_mode="HTML",
        reply_markup=_target_keyboard(),
    )


@router.callback_query(F.data == "bc:open")
async def open_broadcast_cb(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    await state.clear()
    await render_callback(
        callback,
        "<b>📢 Broadcast Pesan</b>\n\n"
        "Pilih target penerima broadcast (semua pengguna atau berdasarkan rank):",
        parse_mode="HTML",
        reply_markup=_target_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "bc:cancel")
async def cancel_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    await state.clear()
    if callback.message is not None:
        await render_callback(
            callback,
            "Broadcast dibatalkan.",
            parse_mode=None,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")]
            ]),
        )
    await callback.answer("Dibatalkan.")


@router.callback_query(F.data.startswith("bc:target:"))
async def select_broadcast_target(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    target_rank = (callback.data or "").split(":", 2)[2]
    if target_rank not in BC_LABELS:
        await callback.answer("Target tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        recipients = await _resolve_recipients(session, target_rank)
    if not recipients:
        await callback.answer(
            f"Belum ada penerima untuk target {BC_LABELS[target_rank]}.", show_alert=True
        )
        return
    await state.set_state(BroadcastState.waiting_for_content)
    await state.update_data(target_rank=target_rank, recipient_count=len(recipients))
    await render_callback(
        callback,
        f"<b>📢 Broadcast → {BC_LABELS[target_rank]}</b>\n"
        f"Estimasi penerima: <b>{len(recipients)}</b> chat (DM/grup).\n\n"
        "Kirim pesan yang ingin di-broadcast (mendukung teks, foto, video, dokumen, atau audio).\n"
        "Kirim /cancel untuk membatalkan.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Batal", callback_data="bc:cancel")]
        ]),
    )
    await callback.answer()


@router.message(BroadcastState.waiting_for_content)
async def receive_broadcast_content(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        await state.clear()
        return
    if message.chat.type != "private":
        await state.clear()
        return
    if message.text and message.text.strip().lower() == "/cancel":
        await state.clear()
        await message.answer("Broadcast dibatalkan.")
        return
    data = await state.get_data()
    target_rank = data.get("target_rank", "all")
    recipient_count = data.get("recipient_count", 0)
    await state.update_data(
        source_chat_id=message.chat.id,
        source_message_id=message.message_id,
    )
    await state.set_state(BroadcastState.waiting_for_confirm)
    await message.answer(
        f"<b>Konfirmasi Broadcast</b>\n\n"
        f"• Target: <b>{BC_LABELS.get(target_rank, target_rank)}</b>\n"
        f"• Jumlah penerima: <b>{recipient_count}</b> chat\n\n"
        "Pastikan pesan di atas sudah benar sebelum dikirim.",
        parse_mode="HTML",
        reply_markup=_confirm_keyboard(),
    )


@router.callback_query(F.data == "bc:send")
async def execute_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    data = await state.get_data()
    target_rank = data.get("target_rank")
    source_chat_id = data.get("source_chat_id")
    source_message_id = data.get("source_message_id")
    if not target_rank or not source_chat_id or not source_message_id:
        await state.clear()
        await callback.answer("Sesi broadcast berakhir. Mulai ulang dari /owner_broadcast.", show_alert=True)
        return
    await state.clear()
    await callback.answer("Mengirim broadcast...")
    await render_callback(
        callback,
        f"⏳ Sedang mengirim broadcast ke target <b>{BC_LABELS.get(target_rank, target_rank)}</b>...",
        parse_mode="HTML",
    )

    factory = get_session_factory()
    async with factory() as session:
        recipients = await _resolve_recipients(session, target_rank)

    sent = 0
    failed = 0
    for uid in recipients:
        try:
            await callback.bot.copy_message(
                chat_id=uid,
                from_chat_id=source_chat_id,
                message_id=source_message_id,
            )
            sent += 1
        except Exception as exc:
            failed += 1
            logger.info("Broadcast failed for user_id=%s: %s", uid, type(exc).__name__)
        await asyncio.sleep(0.04)

    async with factory() as session:
        session.add(BroadcastLog(
            sender_id=callback.from_user.id,
            target_rank=target_rank,
            total_recipients=len(recipients),
            sent_count=sent,
            failed_count=failed,
        ))
        await session.commit()

    await render_callback(
        callback,
        "<b>✅ Broadcast Selesai</b>\n\n"
        f"• Target: <b>{BC_LABELS.get(target_rank, target_rank)}</b>\n"
        f"• Total penerima: <b>{len(recipients)}</b>\n"
        f"• Terkirim: <b>{sent}</b>\n"
        f"• Gagal: <b>{failed}</b>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")]
        ]),
    )
