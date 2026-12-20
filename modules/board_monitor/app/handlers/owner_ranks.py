"""Owner-only rank management: Owner > Admin > VIP > Basic."""
from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.access_service import (
    RANK_ADMIN,
    RANK_BASIC,
    RANK_OWNER,
    RANK_VIP,
    count_users_by_rank,
    grant_admin,
    is_owner,
    list_admins,
    revoke_admin,
)
from app.config import get_settings
from app.database import TelegramUser, get_session_factory
from app.handlers.ui import render_callback

router = Router(name="owner_ranks")


def _ranks_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Muat Ulang", callback_data="ranks:refresh")],
        [InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")],
    ])


async def _build_ranks_text() -> str:
    factory = get_session_factory()
    async with factory() as session:
        counts = await count_users_by_rank(session)
        admins = await list_admins(session)
        admin_lines = []
        for adm in admins:
            user = await session.get(TelegramUser, adm.user_id)
            if user and user.username:
                label = f"@{html.escape(user.username)}"
            elif user and (user.first_name or user.last_name):
                label = html.escape(f"{user.first_name} {user.last_name}".strip())
            else:
                label = "-"
            admin_lines.append(f"• <code>{adm.user_id}</code> ({label})")
    owner_lines = [f"• <code>{oid}</code>" for oid in sorted(get_settings().owner_ids)] or ["• Belum diatur"]
    admin_block = "\n".join(admin_lines) if admin_lines else "• Belum ada Admin."
    return (
        "<b>👑 Manajemen Rank (Khusus Owner)</b>\n\n"
        f"• 👑 Owner: <b>{counts[RANK_OWNER]}</b>\n"
        f"• 🛡 Admin: <b>{counts[RANK_ADMIN]}</b>\n"
        f"• 💎 VIP: <b>{counts[RANK_VIP]}</b>\n"
        f"• 👤 Basic: <b>{counts[RANK_BASIC]}</b>\n\n"
        "<b>Daftar Owner (dari ENV)</b>\n" + "\n".join(owner_lines) + "\n\n"
        "<b>Daftar Admin</b>\n" + admin_block + "\n\n"
        "<b>Perintah Kelola Rank:</b>\n"
        "• <code>/owner_admin ID</code> — angkat Admin\n"
        "• <code>/owner_unadmin ID</code> — cabut Admin\n"
        "• <code>/owner_vip ID HARI|permanent</code> — beri VIP\n"
        "• <code>/owner_unvip ID</code> — cabut VIP\n"
        "• <code>/owner_vips</code> — daftar VIP"
    )


@router.message(Command("owner_ranks"))
async def open_owner_ranks(message: Message) -> None:
    if not is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    await message.answer(
        await _build_ranks_text(),
        parse_mode="HTML",
        reply_markup=_ranks_keyboard(),
    )


@router.callback_query(F.data == "ranks:refresh")
async def refresh_ranks(callback: CallbackQuery) -> None:
    if not is_owner(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    await render_callback(
        callback,
        await _build_ranks_text(),
        parse_mode="HTML",
        reply_markup=_ranks_keyboard(),
    )
    await callback.answer("Diperbarui.")


@router.callback_query(F.data == "ranks:open")
async def open_ranks_callback(callback: CallbackQuery) -> None:
    if not is_owner(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner untuk mengubah rank.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    await render_callback(
        callback,
        await _build_ranks_text(),
        parse_mode="HTML",
        reply_markup=_ranks_keyboard(),
    )
    await callback.answer()


@router.message(Command("owner_admin"))
async def owner_grant_admin(message: Message) -> None:
    if not is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/owner_admin ID_TELEGRAM</code>", parse_mode="HTML")
        return
    target_id = int(parts[1])
    try:
        factory = get_session_factory()
        async with factory() as session:
            await grant_admin(session, target_id, message.from_user.id)
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}")
        return
    try:
        await message.bot.send_message(
            target_id,
            "🛡 Akun kamu telah diangkat menjadi <b>Admin</b>.\n"
            "Kamu sekarang dapat mengakses panel pengelolaan (kecuali ubah rank).",
            parse_mode="HTML",
        )
    except Exception:
        pass
    await message.answer(
        f"🛡 Pengguna <code>{target_id}</code> berhasil diangkat menjadi <b>Admin</b>.",
        parse_mode="HTML",
    )


@router.message(Command("owner_unadmin"))
async def owner_revoke_admin(message: Message) -> None:
    if not is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/owner_unadmin ID_TELEGRAM</code>", parse_mode="HTML")
        return
    target_id = int(parts[1])
    factory = get_session_factory()
    async with factory() as session:
        removed = await revoke_admin(session, target_id)
    if removed:
        try:
            await message.bot.send_message(
                target_id,
                "ℹ️ Hak akses <b>Admin</b> pada akun kamu telah dicabut.",
                parse_mode="HTML",
            )
        except Exception:
            pass
        await message.answer(
            f"✅ Rank Admin untuk <code>{target_id}</code> berhasil dicabut.",
            parse_mode="HTML",
        )
    else:
        await message.answer("Pengguna tersebut tidak terdaftar sebagai Admin.")
