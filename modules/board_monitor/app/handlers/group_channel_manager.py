"""Inline-button UI for the owner's regular-member group/channel list."""
from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from telethon.errors import FloodWaitError

from app.group_channel_manager.service import (
    find_member_dialog,
    leave_member_dialog,
    list_member_dialogs,
)

router = Router(name="group_channel_manager")
logger = logging.getLogger("group_channel_manager.handlers")
_PAGE_SIZE = 8


def _home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Groups", callback_data="gcm:list:groups:0"),
         InlineKeyboardButton(text="📢 Channels", callback_data="gcm:list:channels:0")],
        [InlineKeyboardButton(text="🔄 Refresh", callback_data="gcm:home")],
        [InlineKeyboardButton(text="↩️ Menu Utama", callback_data="suite:home")],
    ])


def _list_keyboard(items, kind: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        text=(f"{'👥' if kind == 'groups' else '📢'} {item.title}"[:60]),
        callback_data=f"gcm:item:{item.peer_id}",
    )] for item in items]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"gcm:list:{kind}:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text="➡️", callback_data=f"gcm:list:{kind}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="🔄 Refresh", callback_data=f"gcm:list:{kind}:0")])
    rows.append([InlineKeyboardButton(text="↩️ Kategori", callback_data="gcm:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _private_callback(callback: CallbackQuery) -> bool:
    return callback.message is not None and callback.message.chat.type == "private"


async def _send_home(message: Message) -> None:
    if message.chat.type != "private":
        await message.answer("Group & Channel Manager hanya dapat digunakan melalui chat pribadi bot.")
        return
    await message.answer(
        "<b>🗂 Group & Channel Manager</b>\n\n"
        "Pilih daftar grup atau channel yang kamu ikuti sebagai <b>member biasa</b>. "
        "Akun admin dan pemilik tidak ditampilkan.\n\n"
        "Pilih satu item untuk melihat detail dan konfirmasi sebelum keluar.",
        parse_mode="HTML",
        reply_markup=_home_keyboard(),
    )


@router.message(Command("group_channel_manager"))
@router.message(Command("gcm"))
async def open_manager(message: Message) -> None:
    if message.from_user is None:
        return
    await _send_home(message)


@router.callback_query(F.data == "suite:group_manager")
async def open_manager_from_menu(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    await callback.message.answer(
        "<b>🗂 Group & Channel Manager</b>\n\n"
        "Pilih daftar grup atau channel yang kamu ikuti sebagai <b>member biasa</b>. "
        "Akun admin dan pemilik tidak ditampilkan.\n\n"
        "Pilih satu item untuk melihat detail dan konfirmasi sebelum keluar.",
        parse_mode="HTML",
        reply_markup=_home_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:home")
async def manager_home(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    await callback.message.answer(
        "<b>🗂 Group & Channel Manager</b>\nPilih kategori:",
        parse_mode="HTML", reply_markup=_home_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gcm:list:"))
async def show_member_list(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"groups", "channels"} or not parts[3].isdigit():
        await callback.answer("Permintaan tidak valid.", show_alert=True)
        return
    kind, page = parts[2], int(parts[3])
    await callback.answer("Memuat daftar…")
    try:
        items = await list_member_dialogs(callback.from_user.id, kind)
    except LookupError as exc:
        await callback.message.answer(
            f"⚠️ {html.escape(str(exc))}\nGunakan /connect_telegram untuk menghubungkan akun.",
        )
        return
    except FloodWaitError as exc:
        await callback.message.answer(f"Telegram meminta jeda. Coba lagi setelah {exc.seconds} detik.")
        return
    except Exception as exc:
        logger.error("Could not list %s for owner %s: %s", kind, callback.from_user.id, type(exc).__name__)
        await callback.message.answer("⚠️ Daftar gagal dimuat. Periksa koneksi akun Telegram lalu coba lagi.")
        return

    total = len(items)
    total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = min(page, total_pages - 1)
    page_items = items[page * _PAGE_SIZE:(page + 1) * _PAGE_SIZE]
    title = "Groups" if kind == "groups" else "Channels"
    if not items:
        await callback.message.answer(
            f"<b>{title}</b>\n\nTidak ada {title.lower()} dengan status member biasa yang ditemukan.",
            parse_mode="HTML", reply_markup=_home_keyboard(),
        )
        return
    await callback.message.answer(
        f"<b>{title} — {total} ditemukan</b>\nHalaman {page + 1}/{total_pages}\n\n"
        "Pilih satu item untuk melihat detail:",
        parse_mode="HTML",
        reply_markup=_list_keyboard(page_items, kind, page, total_pages),
    )


@router.callback_query(F.data.startswith("gcm:item:"))
async def show_item(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    try:
        peer_id = int((callback.data or "").split(":", 2)[2])
        item = await find_member_dialog(callback.from_user.id, peer_id)
    except FloodWaitError as exc:
        await callback.answer(f"Telegram meminta jeda {exc.seconds} detik.", show_alert=True)
        return
    except LookupError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    except Exception as exc:
        logger.error("Could not inspect peer for owner %s: %s", callback.from_user.id, type(exc).__name__)
        await callback.answer("Tidak dapat memuat detail. Coba refresh daftar.", show_alert=True)
        return
    if item is None:
        await callback.answer("Item sudah tidak tersedia atau bukan member biasa.", show_alert=True)
        return
    kind_label = "Group" if item.kind == "groups" else "Channel"
    username = f"\\nUsername: @{html.escape(item.username)}" if item.username else ""
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚪 Leave", callback_data=f"gcm:confirm:{peer_id}")],
        [InlineKeyboardButton(text="↩️ Kembali", callback_data=f"gcm:list:{item.kind}:0")],
    ])
    await callback.message.answer(
        f"<b>{kind_label}</b>\\n\\nNama: {html.escape(item.title)}{username}\\n\\n"
        "Keluar dari tempat ini? Bot akan meminta konfirmasi sekali lagi sebelum menjalankan Leave.",
        parse_mode="HTML", reply_markup=keyboard,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gcm:confirm:"))
async def confirm_leave_prompt(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    try:
        peer_id = int((callback.data or "").split(":", 2)[2])
        item = await find_member_dialog(callback.from_user.id, peer_id)
    except FloodWaitError as exc:
        await callback.answer(f"Telegram meminta jeda {exc.seconds} detik.", show_alert=True)
        return
    except LookupError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    except Exception as exc:
        logger.error("Could not verify leave target for owner %s: %s", callback.from_user.id, type(exc).__name__)
        await callback.answer("Tidak dapat memverifikasi item. Muat ulang daftar.", show_alert=True)
        return
    if item is None:
        await callback.answer("Item tidak ditemukan atau status keanggotaannya berubah.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ya, Leave", callback_data=f"gcm:leave:{peer_id}")],
        [InlineKeyboardButton(text="Batal", callback_data=f"gcm:item:{peer_id}")],
    ])
    await callback.message.answer(
        f"<b>Konfirmasi Leave</b>\\n\\nKamu akan keluar dari:\\n<b>{html.escape(item.title)}</b>\\n\\n"
        "Tindakan ini dilakukan oleh akun Telegram yang terhubung dan tidak dapat dibatalkan oleh bot.",
        parse_mode="HTML", reply_markup=keyboard,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gcm:leave:"))
async def leave_selected_dialog(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    raw = (callback.data or "").split(":", 2)[2]
    try:
        peer_id = int(raw)
        title = await leave_member_dialog(callback.from_user.id, peer_id)
    except FloodWaitError as exc:
        await callback.answer(f"Telegram meminta jeda {exc.seconds} detik.", show_alert=True)
        return
    except LookupError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    except PermissionError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    except Exception as exc:
        logger.error("Leave failed for owner %s: %s", callback.from_user.id, type(exc).__name__)
        await callback.answer("Gagal keluar. Coba refresh daftar dan ulangi.", show_alert=True)
        return
    await callback.message.answer(
        f"✅ Berhasil keluar dari <b>{html.escape(title)}</b>.\n\nDaftar sudah berubah; tekan Refresh untuk memuat ulang.",
        parse_mode="HTML", reply_markup=_home_keyboard(),
    )
    await callback.answer("Berhasil Leave.")
