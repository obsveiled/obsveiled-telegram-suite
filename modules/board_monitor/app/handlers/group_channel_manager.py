"""Inline-button UI for Group & Channel Manager with role filters and Leave All."""
from __future__ import annotations

import html
import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from telethon.errors import FloodWaitError

from app.database import MonitoringIdentity, get_session_factory
from app.group_channel_manager.service import (
    find_dialog,
    leave_all_member_dialogs,
    leave_member_dialog,
    list_dialogs,
    list_member_dialogs,
)
from app.handlers.ui import render_callback

router = Router(name="group_channel_manager")
logger = logging.getLogger("group_channel_manager.handlers")
_PAGE_SIZE = 8
_ROLE_LABELS = {
    "all": "Semua",
    "member": "Member",
    "admin": "Admin/Owner",
}
_ROLE_BADGES = {
    "owner": "👑 Owner",
    "admin": "🛡 Admin",
    "member": "👤 Member",
}
_ROLE_ICONS = {
    "owner": "👑",
    "admin": "🛡",
    "member": "👤",
}


class LeaveAllConfirm(StatesGroup):
    waiting_text = State()


def _home_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="👥 Groups", callback_data="gcm:filter:groups"),
            InlineKeyboardButton(text="📢 Channels", callback_data="gcm:filter:channels"),
        ],
        [InlineKeyboardButton(text="👤 Akun Terhubung", callback_data="gcm:account")],
        [InlineKeyboardButton(text="🔄 Refresh", callback_data="gcm:home")],
        [InlineKeyboardButton(text="↩ Menu Utama", callback_data="suite:home")],
    ])


def _filter_keyboard(kind: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Tampilkan Semua", callback_data=f"gcm:list:{kind}:all:0")],
        [InlineKeyboardButton(text="👤 Hanya Member", callback_data=f"gcm:list:{kind}:member:0")],
        [InlineKeyboardButton(text="🛡 Hanya Admin/Owner", callback_data=f"gcm:list:{kind}:admin:0")],
        [InlineKeyboardButton(text="↩ Kategori", callback_data="gcm:home")],
    ])


def _list_keyboard(
    items,
    kind: str,
    role_filter: str,
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=(f"{_ROLE_ICONS.get(item.role, '👤')} {item.title}"[:60]),
                callback_data=f"gcm:item:{item.peer_id}:{role_filter}",
            )
        ]
        for item in items
    ]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅", callback_data=f"gcm:list:{kind}:{role_filter}:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text="➡", callback_data=f"gcm:list:{kind}:{role_filter}:{page + 1}"))
    if nav:
        rows.append(nav)
    if role_filter in {"all", "member"}:
        label = "Groups" if kind == "groups" else "Channels"
        rows.append([
            InlineKeyboardButton(
                text=f"🚪 Leave All {label} (Member)",
                callback_data=f"gcm:leaveall:{kind}",
            )
        ])
    rows.append([InlineKeyboardButton(text="🔄 Refresh", callback_data=f"gcm:list:{kind}:{role_filter}:0")])
    rows.append([InlineKeyboardButton(text="↩ Filter", callback_data=f"gcm:filter:{kind}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _private_callback(callback: CallbackQuery) -> bool:
    return callback.message is not None and callback.message.chat.type == "private"


async def _render(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    await render_callback(callback, text, reply_markup=reply_markup, parse_mode="HTML")


async def _get_personal_identity(user_id: int) -> MonitoringIdentity | None:
    factory = get_session_factory()
    async with factory() as session:
        return await session.scalar(
            select(MonitoringIdentity).where(
                MonitoringIdentity.owner_id == user_id,
                MonitoringIdentity.identity_type == "user",
                MonitoringIdentity.label == f"user:{user_id}:personal",
            )
        )


async def _send_home(message: Message) -> None:
    if message.chat.type != "private":
        await message.answer("Group & Channel Manager hanya dapat digunakan melalui chat pribadi bot.")
        return
    await message.answer(
        "<b>🗂 Group & Channel Manager</b>\n\n"
        "Kelola grup dan channel yang diikuti akun Telegram kamu.\n"
        "Fitur <b>Leave</b> dan <b>Leave All</b> hanya berlaku untuk status <b>Member biasa</b> "
        "(Admin & Owner selalu terlindungi).\n\n"
        "Pilih kategori di bawah:",
        parse_mode="HTML",
        reply_markup=_home_keyboard(),
    )


@router.message(Command("group_channel_manager"))
@router.message(Command("gcm"))
async def open_manager(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    await state.clear()
    await _send_home(message)


@router.callback_query(F.data == "suite:group_manager")
async def open_manager_from_menu(callback: CallbackQuery, state: FSMContext) -> None:
    if not _private_callback(callback):
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    await _render(
        callback,
        "<b>🗂 Group & Channel Manager</b>\n\n"
        "Kelola grup dan channel yang diikuti akun Telegram kamu.\n"
        "Fitur <b>Leave</b> dan <b>Leave All</b> hanya berlaku untuk status <b>Member biasa</b> "
        "(Admin & Owner selalu terlindungi).\n\n"
        "Pilih kategori di bawah:",
        reply_markup=_home_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:home")
async def manager_home(callback: CallbackQuery, state: FSMContext) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    await _render(
        callback,
        "<b>🗂 Group & Channel Manager</b>\nPilih kategori:",
        reply_markup=_home_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gcm:filter:"))
async def choose_filter(callback: CallbackQuery, state: FSMContext) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    kind = (callback.data or "").split(":", 2)[2]
    if kind not in {"groups", "channels"}:
        await callback.answer("Kategori tidak valid.", show_alert=True)
        return
    title = "Groups" if kind == "groups" else "Channels"
    await _render(
        callback,
        f"<b>🗂 Filter {title}</b>\n\n"
        "Pilih daftar yang ingin ditampilkan:\n"
        "• <b>Semua</b> — tampilkan seluruh status dengan label peran\n"
        "• <b>Hanya Member</b> — tempat yang bisa di-Leave\n"
        "• <b>Hanya Admin/Owner</b> — hanya lihat (terlindungi)",
        reply_markup=_filter_keyboard(kind),
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:account")
async def show_account_status(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    record = await _get_personal_identity(callback.from_user.id)
    if record is None:
        status_text = "⚪ Belum terhubung"
        rows = [
            [InlineKeyboardButton(text="🔗 Hubungkan Akun", callback_data="gcm:connect")],
            [InlineKeyboardButton(text="↩ Kembali", callback_data="gcm:home")],
        ]
    elif record.is_active:
        status_text = "🟢 Aktif"
        rows = [
            [InlineKeyboardButton(text="🔄 Ganti Akun", callback_data="gcm:connect")],
            [InlineKeyboardButton(text="🔌 Putuskan Akun", callback_data="gcm:logout_confirm")],
            [InlineKeyboardButton(text="↩ Kembali", callback_data="gcm:home")],
        ]
    else:
        status_text = "⏸ Terputus"
        rows = [
            [InlineKeyboardButton(text="🔗 Hubungkan Akun", callback_data="gcm:connect")],
            [InlineKeyboardButton(text="↩ Kembali", callback_data="gcm:home")],
        ]
    await _render(
        callback,
        "<b>👤 Akun Telegram Terhubung</b>\n\n"
        f"Status: <b>{status_text}</b>\n\n"
        "Sesi disimpan sampai kamu menekan <b>Putuskan Akun</b>.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:connect")
async def show_connect_guide(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩ Kembali", callback_data="gcm:account")],
    ])
    await _render(
        callback,
        "<b>🔗 Hubungkan Akun Telegram</b>\n\n"
        "Untuk menghubungkan atau mengganti akun Telegram pribadi, jalankan perintah:\n"
        "<code>/connect_telegram</code>\n\n"
        "Ikuti panduan login via <b>QR</b> atau <b>OTP</b> yang ditampilkan oleh bot.",
        reply_markup=keyboard,
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:logout_confirm")
async def confirm_logout_prompt(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ya, Putuskan", callback_data="gcm:logout")],
        [InlineKeyboardButton(text="Batal", callback_data="gcm:account")],
    ])
    await _render(
        callback,
        "<b>Konfirmasi Putuskan Akun</b>\n\n"
        "Apakah kamu yakin ingin memutus koneksi akun Telegram dari Group & Channel Manager?\n\n"
        "Kamu dapat menghubungkannya kembali kapan saja dengan /connect_telegram.",
        reply_markup=keyboard,
    )
    await callback.answer()


@router.callback_query(F.data == "gcm:logout")
async def disconnect_account(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.scalar(
            select(MonitoringIdentity).where(
                MonitoringIdentity.owner_id == callback.from_user.id,
                MonitoringIdentity.identity_type == "user",
                MonitoringIdentity.label == f"user:{callback.from_user.id}:personal",
            )
        )
        if record is not None:
            record.is_active = False
            await session.commit()
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩ Kembali ke Akun", callback_data="gcm:account")],
    ])
    await _render(
        callback,
        "<b>🔌 Akun Berhasil Diputus</b>\n\n"
        "Koneksi akun Telegram pribadi telah dinonaktifkan.\n"
        "Gunakan /connect_telegram untuk menghubungkan kembali.",
        reply_markup=keyboard,
    )
    await callback.answer("Akun berhasil diputus.")


@router.callback_query(F.data.startswith("gcm:list:"))
async def show_dialog_list(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    # Supports both gcm:list:<kind>:<role>:<page> and legacy gcm:list:<kind>:<page>.
    if len(parts) == 4 and parts[2] in {"groups", "channels"} and parts[3].isdigit():
        kind, role_filter, page = parts[2], "member", int(parts[3])
    elif (
        len(parts) == 5
        and parts[2] in {"groups", "channels"}
        and parts[3] in _ROLE_LABELS
        and parts[4].isdigit()
    ):
        kind, role_filter, page = parts[2], parts[3], int(parts[4])
    else:
        await callback.answer("Permintaan tidak valid.", show_alert=True)
        return

    await callback.answer("Memuat daftar…")
    try:
        items = await list_dialogs(callback.from_user.id, kind, role_filter=role_filter)
    except LookupError as exc:
        await _render(
            callback,
            f"⚠ {html.escape(str(exc))}\nGunakan /connect_telegram untuk menghubungkan akun.",
            reply_markup=_home_keyboard(),
        )
        return
    except FloodWaitError as exc:
        await _render(
            callback,
            f"Telegram meminta jeda. Coba lagi setelah {exc.seconds} detik.",
            reply_markup=_home_keyboard(),
        )
        return
    except Exception as exc:
        logger.error("Could not list %s for owner %s: %s", kind, callback.from_user.id, type(exc).__name__)
        await _render(
            callback,
            "⚠ Daftar gagal dimuat. Periksa koneksi akun Telegram lalu coba lagi.",
            reply_markup=_home_keyboard(),
        )
        return

    total = len(items)
    total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = min(page, total_pages - 1)
    page_items = items[page * _PAGE_SIZE:(page + 1) * _PAGE_SIZE]
    title = "Groups" if kind == "groups" else "Channels"
    role_title = _ROLE_LABELS[role_filter]
    if not items:
        await _render(
            callback,
            f"<b>{title} ({role_title})</b>\n\nTidak ada {title.lower()} yang cocok dengan filter ini.",
            reply_markup=_filter_keyboard(kind),
        )
        return
    await _render(
        callback,
        f"<b>{title} ({role_title}) — {total} ditemukan</b>\n"
        f"Halaman {page + 1}/{total_pages}\n\n"
        "Pilih satu item untuk melihat detail:",
        reply_markup=_list_keyboard(page_items, kind, role_filter, page, total_pages),
    )


@router.callback_query(F.data.startswith("gcm:item:"))
async def show_item(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    try:
        peer_id = int(parts[2])
        role_filter = parts[3] if len(parts) > 3 and parts[3] in _ROLE_LABELS else "member"
        item = await find_dialog(callback.from_user.id, peer_id)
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
        await callback.answer("Item sudah tidak tersedia.", show_alert=True)
        return
    kind_label = "Group" if item.kind == "groups" else "Channel"
    role_badge = _ROLE_BADGES.get(item.role, "👤 Member")
    username = f"\nUsername: @{html.escape(item.username)}" if item.username else ""
    rows = []
    if item.role == "member":
        rows.append([InlineKeyboardButton(text="🚪 Leave", callback_data=f"gcm:confirm:{peer_id}")])
        note = "Keluar dari tempat ini? Bot akan meminta konfirmasi sekali lagi sebelum menjalankan Leave."
    else:
        note = "🛡 Kamu adalah Admin/Owner di sini. Item ini terlindungi dan tidak dapat di-Leave lewat bot."
    rows.append([InlineKeyboardButton(text="↩ Kembali", callback_data=f"gcm:list:{item.kind}:{role_filter}:0")])
    await _render(
        callback,
        f"<b>{kind_label}</b>\n\n"
        f"Nama: {html.escape(item.title)}{username}\n"
        f"Peran: <b>{role_badge}</b>\n\n"
        f"{note}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gcm:confirm:"))
async def confirm_leave_prompt(callback: CallbackQuery) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    try:
        peer_id = int((callback.data or "").split(":", 2)[2])
        item = await find_dialog(callback.from_user.id, peer_id)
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
    if item is None or item.role != "member":
        await callback.answer("Item tidak ditemukan atau kamu adalah Admin/Owner.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Ya, Leave", callback_data=f"gcm:leave:{peer_id}")],
        [InlineKeyboardButton(text="Batal", callback_data=f"gcm:item:{peer_id}:member")],
    ])
    await _render(
        callback,
        f"<b>Konfirmasi Leave</b>\n\nKamu akan keluar dari:\n<b>{html.escape(item.title)}</b>\n\n"
        "Tindakan ini dilakukan oleh akun Telegram yang terhubung dan tidak dapat dibatalkan oleh bot.",
        reply_markup=keyboard,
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
    await _render(
        callback,
        f"✅ Berhasil keluar dari <b>{html.escape(title)}</b>.\n\nDaftar sudah berubah; tekan Refresh untuk memuat ulang.",
        reply_markup=_home_keyboard(),
    )
    await callback.answer("Berhasil Leave.")


@router.callback_query(F.data.startswith("gcm:leaveall:"))
async def start_leave_all(callback: CallbackQuery, state: FSMContext) -> None:
    if not _private_callback(callback):
        await callback.answer("Gunakan menu ini melalui chat pribadi bot.", show_alert=True)
        return
    kind = (callback.data or "").split(":", 2)[2]
    if kind not in {"groups", "channels"}:
        await callback.answer("Kategori tidak valid.", show_alert=True)
        return
    await callback.answer("Menghitung daftar member…")
    try:
        members = await list_member_dialogs(callback.from_user.id, kind)
    except Exception as exc:
        logger.error("Could not count member dialogs for %s: %s", callback.from_user.id, type(exc).__name__)
        await _render(
            callback,
            "⚠ Gagal menghitung daftar. Pastikan akun Telegram masih terhubung lalu coba lagi.",
            reply_markup=_home_keyboard(),
        )
        return
    title = "Groups" if kind == "groups" else "Channels"
    if not members:
        await _render(
            callback,
            f"<b>Leave All {title}</b>\n\nTidak ada {title.lower()} dengan status Member biasa untuk dikeluarkan.",
            reply_markup=_filter_keyboard(kind),
        )
        return
    await state.set_state(LeaveAllConfirm.waiting_text)
    await state.update_data(kind=kind, count=len(members))
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Batal", callback_data=f"gcm:filter:{kind}")],
    ])
    await _render(
        callback,
        f"<b>⚠ Konfirmasi Leave All {title}</b>\n\n"
        f"Ditemukan <b>{len(members)} {title.lower()}</b> dengan status <b>Member biasa</b>.\n"
        "Grup/channel tempat kamu menjadi <b>Admin atau Owner tidak akan disentuh</b>.\n\n"
        "Untuk melanjutkan, ketik <code>LEAVE</code> sekarang.",
        reply_markup=keyboard,
    )


@router.message(LeaveAllConfirm.waiting_text)
async def execute_leave_all(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await state.clear()
        return
    text = (message.text or "").strip().upper()
    data = await state.get_data()
    kind = data.get("kind", "channels")
    await state.clear()
    if text != "LEAVE":
        await message.answer(
            "Konfirmasi dibatalkan (teks bukan <code>LEAVE</code>). Tidak ada grup/channel yang ditinggalkan.",
            parse_mode="HTML",
            reply_markup=_filter_keyboard(kind),
        )
        return
    title = "Groups" if kind == "groups" else "Channels"
    await message.answer(f"⏳ Memproses Leave All {title} khusus Member biasa…")
    try:
        left_count, skipped = await leave_all_member_dialogs(message.from_user.id, kind)
    except FloodWaitError as exc:
        await message.answer(
            f"⚠ Telegram meminta jeda {exc.seconds} detik. Sebagian proses mungkin tertunda; coba cek ulang daftar.",
            reply_markup=_home_keyboard(),
        )
        return
    except Exception as exc:
        logger.error("Leave all failed for %s: %s", message.from_user.id, type(exc).__name__)
        await message.answer(
            "⚠ Leave All gagal dijalankan. Periksa koneksi akun Telegram dan coba lagi.",
            reply_markup=_home_keyboard(),
        )
        return
    await message.answer(
        f"✅ <b>Leave All {title} Selesai</b>\n\n"
        f"• Berhasil keluar: <b>{left_count}</b> (Member biasa)\n"
        f"• Dilewati (Admin/Owner): <b>{skipped}</b>",
        parse_mode="HTML",
        reply_markup=_home_keyboard(),
    )
