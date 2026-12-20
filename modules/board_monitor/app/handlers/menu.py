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

from app.config import get_settings
from app.database import get_session_factory
from app.handlers.ui import render_callback
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="suite_menu")


def _menu_keyboard() -> InlineKeyboardMarkup:
    """Top-level menu shown by /start and /menu."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔗 Public Link Scanner", callback_data="suite:public_scanner")],
        [InlineKeyboardButton(text="📊 Board Monitor", callback_data="suite:board_monitor")],
        [InlineKeyboardButton(text="🗂 Group & Channel Manager", callback_data="suite:group_manager")],
        [
            InlineKeyboardButton(text="👤 Akun Saya", callback_data="suite:account"),
            InlineKeyboardButton(text="👑 Membership", callback_data="suite:membership"),
        ],
    ])


def _board_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📌 Request Board", callback_data="menu:boards")],
        [InlineKeyboardButton(text="🔔 Keyword Alert", callback_data="menu:keywords")],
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
    await message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard())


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
    await message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard())


@router.callback_query(F.data == "suite:home")
async def show_suite_home(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Menu ini hanya dapat digunakan melalui chat pribadi bot.", show_alert=True)
        return
    if callback.message is not None:
        await render_callback(
            callback,
            "Silakan pilih layanan yang ingin digunakan.",
            reply_markup=_menu_keyboard(),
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
    is_owner = callback.from_user.id in get_settings().owner_ids
    async with factory() as session:
        effective_plan = await get_effective_plan(session, callback.from_user.id)
    plan = "Owner (VIP)" if is_owner else effective_plan.capitalize()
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
            "<b>📌 Request Board</b>\n"
            "• /add_board — tambah MasterPoll board\n"
            "• /my_boards — lihat daftar dan jumlah arsip\n"
            "• /board_archive ID [HALAMAN] — buka arsip\n"
            "• /remove_board ID — nonaktifkan board"
        )
    elif action == "keywords":
        text = (
            "<b>🔔 Keyword Alert</b>\n"
            "• /keyword_source_add — tambah base channel\n"
            "• /keyword_add KATA — tambah keyword\n"
            "• /keyword_link ID_KEYWORD ID_SUMBER — hubungkan\n"
            "• /my_keywords — lihat keyword\n"
            "• /my_keyword_sources — lihat sumber\n"
            "• /keyword_toggle ID on|off — aktif/nonaktifkan keyword\n"
            "• /keyword_source_toggle ID on|off — aktif/nonaktifkan sumber\n"
            "• /connect_telegram — hubungkan akun pribadi dengan skrip lokal terenkripsi\n"
            "• /my_monitoring_accounts — lihat akun pemantau pribadi\n"
            "• /disconnect_telegram — hentikan penggunaan akun pribadi"
        )
    elif action == "help":
        factory = get_session_factory()
        async with factory() as session:
            await ensure_default_templates(session)
            text = await render_message(
                session, "help", _user_context(callback.from_user)
            )
    else:
        await callback.answer("Menu tidak tersedia.", show_alert=True)
        return
    await render_callback(
        callback, text, parse_mode="HTML", reply_markup=_board_menu_keyboard()
    )
    await callback.answer()
