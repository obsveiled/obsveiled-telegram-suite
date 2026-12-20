"""Unified suite home menu plus Board Monitor navigation."""
from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app.access_service import get_user_rank, is_owner, is_staff, rank_badge
from app.database import get_session_factory
from app.handlers.ui import render_callback
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="suite_menu")


def _menu_keyboard(staff_role: str | None = None) -> InlineKeyboardMarkup:
    """Top-level menu shown by /start and /menu."""
    rows = [
        [InlineKeyboardButton(text="🔗 Public Link Scanner", callback_data="suite:public_scanner")],
        [InlineKeyboardButton(text="📊 Board Monitor", callback_data="suite:board_monitor")],
        [InlineKeyboardButton(text="🗂 Group & Channel Manager", callback_data="suite:group_manager")],
        [
            InlineKeyboardButton(text="👤 Akun Saya", callback_data="suite:account"),
            InlineKeyboardButton(text="👑 Membership", callback_data="suite:membership"),
        ],
        [InlineKeyboardButton(text="📩 Hubungi Owner", callback_data="suite:contact_owner")],
    ]
    if staff_role == "owner":
        rows.append([InlineKeyboardButton(text="👑 Panel Owner", callback_data="owner:panel")])
    elif staff_role == "admin":
        rows.append([InlineKeyboardButton(text="🛡 Panel Admin", callback_data="owner:panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _staff_role_for(user_id: int | None) -> str | None:
    if user_id is None:
        return None
    if is_owner(user_id):
        return "owner"
    factory = get_session_factory()
    async with factory() as session:
        if await is_staff(session, user_id):
            return "admin"
    return None


def _board_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📌 Request Board", callback_data="menu:boards")],
        [InlineKeyboardButton(text="🔔 Keyword Alert", callback_data="menu:keywords")],
        [InlineKeyboardButton(text="🔌 Akun Pemantau (Worker)", callback_data="worker:panel")],
        [InlineKeyboardButton(text="ℹ Bantuan Board Monitor", callback_data="menu:help")],
        [InlineKeyboardButton(text="↩ Menu Utama", callback_data="suite:home")],
    ])


def _back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩ Menu Utama", callback_data="suite:home")],
    ])


def _user_context(user) -> dict:
    full_name = " ".join(part for part in (user.first_name, user.last_name) if part)
    return {
        "ID": user.id,
        "NAME": user.first_name or "",
        "SURNAME": user.last_name or "",
        "NAMESURNAME": full_name,
        "USERNAME": user.username or "",
        "LANG": user.language_code or "",
        "DATE": "",
        "TIME": "",
        "WEEKDAY": "",
        "MENTION": "",
        "GROUPNAME": "",
        "PLAN": "Basic",
    }


async def _send_menu(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Menu layanan hanya dapat digunakan melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        await ensure_default_templates(session)
        context = _user_context(message.from_user)
        context["PLAN"] = (await get_effective_plan(session, message.from_user.id)).capitalize()
        text = await render_message(session, "main_menu", context)
    staff_role = await _staff_role_for(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard(staff_role))


@router.message(Command("my_id"))
async def show_my_id(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Informasi akun hanya dapat dilihat melalui chat pribadi bot.")
        return
    await message.answer(
        f"Telegram ID kamu: <code>{message.from_user.id}</code>",
        parse_mode="HTML",
    )


@router.message(Command("menu"))
async def show_menu(message: Message) -> None:
    await _send_menu(message)


@router.message(Command("help"))
async def show_help(message: Message) -> None:
    if message.from_user is None:
        return
    factory = get_session_factory()
    async with factory() as session:
        await ensure_default_templates(session)
        text = await render_message(session, "help", _user_context(message.from_user))
    staff_role = await _staff_role_for(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard(staff_role))


@router.callback_query(F.data == "suite:home")
async def show_suite_home(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    if callback.message is not None:
        await render_callback(
            callback,
            "Silakan pilih layanan yang ingin digunakan.",
            reply_markup=_menu_keyboard(await _staff_role_for(callback.from_user.id)),
            parse_mode=None,
        )
    await callback.answer()


@router.callback_query(F.data == "suite:public_scanner")
async def show_public_scanner(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    if callback.message is not None:
        await render_callback(
            callback,
            "<b>🔗 Public Link Scanner</b>\n\n"
            "Pindai username profil dan public link dari channel publik yang kamu miliki/kelola.\n\n"
            "• /scan — pilih metode login\n"
            "• /scan qr — login QR Telegram\n"
            "• /scan otp — login nomor telepon dan kode\n"
            "• /cancel — hentikan proses aktif\n"
            "• /clearall — bersihkan proses scan milikmu\n\n"
            "<i>Login hanya dilakukan melalui sesi Telegram milikmu sendiri.</i>",
            parse_mode="HTML",
            reply_markup=_back_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data == "suite:board_monitor")
async def show_board_monitor(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    if callback.message is not None:
        await render_callback(
            callback,
            "<b>📊 Board Monitor</b>\n\n"
            "Kelola MasterPoll Request Board, arsip request, Keyword Alert, "
            "akun pemantau, dan notifikasi.",
            parse_mode="HTML",
            reply_markup=_board_menu_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data == "suite:account")
async def show_account(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        rank = await get_user_rank(session, callback.from_user.id)
        effective_plan = await get_effective_plan(session, callback.from_user.id)
    plan = "👑 Owner (Akses Penuh)" if effective_plan == "owner" else f"{rank_badge(rank)} ({effective_plan.capitalize()})"
    name = html.escape(" ".join(part for part in (
        callback.from_user.first_name or "",
        callback.from_user.last_name or "",
    ) if part) or "-")
    username = html.escape(
        f"@{callback.from_user.username}" if callback.from_user.username else "-"
    )
    if callback.message is not None:
        await render_callback(
            callback,
            "<b>👤 Akun Saya</b>\n\n"
            f"Nama: {name or '-'}\n"
            f"Telegram ID: <code>{callback.from_user.id}</code>\n"
            f"Username: {username}\n"
            f"Membership: <b>{plan}</b>",
            parse_mode="HTML",
            reply_markup=_back_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data == "suite:membership")
async def show_membership(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        basic = await get_plan(session, "basic")
        vip = await get_plan(session, "vip")
        current = (await get_effective_plan(session, callback.from_user.id)).capitalize()
        basic_intro = await render_message(session, "basic_plan", {
            "BOARD_LIMIT": basic.max_boards,
        })
        vip_intro = await render_message(session, "vip_plan", {
            "BOARD_LIMIT": vip.max_boards,
        })

    def plan_details(plan) -> str:
        return "\n".join([
            f"• Request Board: {'aktif' if plan.request_board else 'nonaktif'}",
            f"• Keyword Alert: {'aktif' if plan.keyword_alert else 'nonaktif'} "
            f"({plan.max_keyword_sources} sumber, {plan.max_keywords} keyword)",
            f"• Notifikasi DM: {'aktif' if plan.allow_dm else 'nonaktif'}",
            f"• Grup: {'diizinkan' if plan.allow_groups else 'tidak diizinkan'}",
            f"• Channel: {'diizinkan' if plan.allow_channels else 'tidak diizinkan'}",
            f"• Daily digest: {'aktif' if plan.daily_digest else 'nonaktif'}",
        ])

    text = (
        "<b>👑 Membership</b>\n\n"
        f"Status akun: <b>{current}</b>\n\n"
        f"{basic_intro}\n{plan_details(basic)}\n\n"
        f"{vip_intro}\n{plan_details(vip)}\n\n"
        "Benefit dan batas paket Board Monitor dapat diatur oleh Owner.\n"
        "Public Link Scanner memakai kuota terpisah: maksimal 5 scan dalam 60 menit."
    )
    if callback.message is not None:
        await render_callback(callback, text, parse_mode="HTML", reply_markup=_back_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("menu:"))
async def handle_menu_callback(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    if callback.message is None:
        await callback.answer()
        return
    action = (callback.data or "").split(":", 1)[1]
    if action == "boards":
        text = (
            "<b>📌 Request Board</b>\n\n"
            "Pilih aksi di bawah untuk mengelola MasterPoll Request Board:"
        )
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="➕ Tambah Board", callback_data="board_add:start")],
            [InlineKeyboardButton(text="📋 Daftar & Arsip Board", callback_data="board_list")],
            [InlineKeyboardButton(text="🔌 Akun Pemantau (Worker)", callback_data="worker:panel")],
            [InlineKeyboardButton(text="↩ Board Monitor", callback_data="suite:board_monitor")],
        ])
    elif action == "keywords":
        text = (
            "<b>🔔 Keyword Alert (Menfess Monitor)</b>\n\n"
            "Pilih aksi di bawah — tidak perlu hafal command panjang:"
        )
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Tambah Sumber", callback_data="kw_ui:add_source"),
                InlineKeyboardButton(text="📋 Daftar Sumber", callback_data="kw_ui:list_sources"),
            ],
            [
                InlineKeyboardButton(text="➕ Tambah Keyword", callback_data="kw_ui:add_kw"),
                InlineKeyboardButton(text="🔑 Daftar Keyword", callback_data="kw_ui:list_kw"),
            ],
            [
                InlineKeyboardButton(text="🚫 Tambah Banned", callback_data="kw_ui:add_banned"),
                InlineKeyboardButton(text="📋 Daftar Banned", callback_data="kw_ui:list_banned"),
            ],
            [InlineKeyboardButton(text="🔌 Akun Pemantau (Worker)", callback_data="worker:panel")],
            [InlineKeyboardButton(text="↩ Board Monitor", callback_data="suite:board_monitor")],
        ])
    elif action == "help":
        factory = get_session_factory()
        async with factory() as session:
            await ensure_default_templates(session)
            text = await render_message(
                session, "help", _user_context(callback.from_user)
            )
        markup = _board_menu_keyboard()
    else:
        await callback.answer("Menu tidak tersedia.", show_alert=True)
        return
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()
