"""Hubungi Owner: relay user text/media/files to Owners and route direct replies back."""
from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app.access_service import get_user_rank, is_owner, rank_badge
from app.config import get_settings
from app.database import SupportMessage, get_session_factory
from app.handlers.ui import render_callback

logger = logging.getLogger("board_monitor.support")
router = Router(name="support_contact_owner")


class SupportState(StatesGroup):
    waiting_for_message = State()


def _cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Batal", callback_data="support:cancel")]
    ])


def _home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩ Menu Utama", callback_data="suite:home")]
    ])


@router.message(Command("hubungi", "contact"))
async def open_contact_owner_cmd(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await message.answer("Fitur Hubungi Owner hanya dapat digunakan melalui chat pribadi bot.")
        return
    await state.set_state(SupportState.waiting_for_message)
    await message.answer(
        "<b>📩 Hubungi Owner</b>\n\n"
        "Kirim pesan kamu sekarang (mendukung teks, foto, video, dokumen/file, audio, atau voice).\n"
        "Owner akan membalas langsung ke pesan tersebut melalui bot ini.",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )


@router.callback_query(F.data == "suite:contact_owner")
async def open_contact_owner_cb(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    await state.set_state(SupportState.waiting_for_message)
    await render_callback(
        callback,
        "<b>📩 Hubungi Owner</b>\n\n"
        "Kirim pesan kamu sekarang (mendukung teks, foto, video, dokumen/file, audio, atau voice).\n"
        "Owner akan membalas langsung ke pesan tersebut melalui bot ini.",
        parse_mode="HTML",
        reply_markup=_cancel_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "support:cancel")
async def cancel_contact_owner(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        await render_callback(
            callback,
            "Pengiriman pesan ke Owner dibatalkan.",
            parse_mode=None,
            reply_markup=_home_keyboard(),
        )
    await callback.answer("Dibatalkan.")


@router.message(SupportState.waiting_for_message)
async def relay_user_message_to_owner(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await state.clear()
        return
    if message.text and message.text.strip().lower() == "/cancel":
        await state.clear()
        await message.answer("Pengiriman pesan dibatalkan.", reply_markup=_home_keyboard())
        return

    owner_ids = sorted(get_settings().owner_ids)
    if not owner_ids:
        await state.clear()
        await message.answer(
            "⚠️ Kontak Owner belum dikonfigurasi saat ini.",
            reply_markup=_home_keyboard(),
        )
        return

    user = message.from_user
    factory = get_session_factory()
    async with factory() as session:
        rank = await get_user_rank(session, user.id)
    badge = rank_badge(rank)
    full_name = html.escape(" ".join(part for part in (user.first_name or "", user.last_name or "") if part) or "-")
    username = f"@{html.escape(user.username)}" if user.username else "—"
    header = (
        "<b>📩 Pesan Masuk (Hubungi Owner)</b>\n"
        f"• Dari: {full_name} ({username})\n"
        f"• Rank: {badge}\n"
        f"• ID: <code>{user.id}</code>\n\n"
        "<i>Balas (reply) langsung pesan ini atau pesan lampiran di bawah untuk mengirim jawaban ke pengguna.</i>"
    )

    delivered = 0
    mappings: list[SupportMessage] = []
    for owner_id in owner_ids:
        try:
            header_msg = await message.bot.send_message(owner_id, header, parse_mode="HTML")
            mappings.append(SupportMessage(
                user_id=user.id,
                user_message_id=message.message_id,
                owner_chat_id=owner_id,
                owner_message_id=header_msg.message_id,
            ))
            copied = await message.bot.copy_message(
                chat_id=owner_id,
                from_chat_id=message.chat.id,
                message_id=message.message_id,
                reply_to_message_id=header_msg.message_id,
            )
            mappings.append(SupportMessage(
                user_id=user.id,
                user_message_id=message.message_id,
                owner_chat_id=owner_id,
                owner_message_id=copied.message_id,
            ))
            delivered += 1
        except Exception as exc:
            logger.warning("Failed to relay support message to owner_id=%s: %s", owner_id, type(exc).__name__)

    if mappings:
        async with factory() as session:
            session.add_all(mappings)
            await session.commit()

    await state.clear()
    if delivered > 0:
        await message.answer(
            "✅ Pesan kamu sudah dikirim ke Owner. Silakan tunggu balasan langsung di chat ini.",
            reply_markup=_home_keyboard(),
        )
    else:
        await message.answer(
            "⚠️ Maaf, pesan gagal diteruskan ke Owner saat ini. Coba lagi nanti.",
            reply_markup=_home_keyboard(),
        )


@router.message(F.reply_to_message)
async def relay_owner_reply_to_user(message: Message) -> None:
    """When an Owner replies directly to a forwarded support message, send it back to the user."""
    if message.from_user is None or message.chat.type != "private":
        return
    if not is_owner(message.from_user.id):
        return
    replied = message.reply_to_message
    if replied is None:
        return

    factory = get_session_factory()
    async with factory() as session:
        mapping = await session.scalar(
            select(SupportMessage).where(
                SupportMessage.owner_chat_id == message.chat.id,
                SupportMessage.owner_message_id == replied.message_id,
            )
        )
    if mapping is None:
        return

    try:
        await message.bot.send_message(
            mapping.user_id,
            "<b>💬 Balasan dari Owner:</b>",
            parse_mode="HTML",
        )
        await message.bot.copy_message(
            chat_id=mapping.user_id,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
        await message.answer(
            f"✅ Balasan terkirim ke pengguna <code>{mapping.user_id}</code>.",
            parse_mode="HTML",
        )
    except Exception as exc:
        logger.warning("Failed to relay owner reply to user_id=%s: %s", mapping.user_id, type(exc).__name__)
        await message.answer(
            f"⚠️ Gagal mengirim balasan ke <code>{mapping.user_id}</code> ({type(exc).__name__}).",
            parse_mode="HTML",
        )
