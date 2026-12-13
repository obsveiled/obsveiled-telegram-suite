"""Main menu and help navigation for public bot users."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.database import get_session_factory
from app.plan_service import get_effective_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="public_menu")


def _menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📌 Request Board", callback_data="menu:boards")],
        [InlineKeyboardButton(text="🔔 Keyword Alert", callback_data="menu:keywords")],
        [InlineKeyboardButton(text="ℹ️ Bantuan", callback_data="menu:help")],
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
    factory = get_session_factory()
    async with factory() as session:
        await ensure_default_templates(session)
        context = _user_context(message.from_user)
        context["PLAN"] = (await get_effective_plan(session, message.from_user.id)).capitalize()
        text = await render_message(session, "main_menu", context)
    await message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard())


@router.message(Command("my_id"))
async def show_my_id(message: Message) -> None:
    if message.from_user is not None:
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


@router.callback_query(F.data.startswith("menu:"))
async def handle_menu_callback(callback: CallbackQuery) -> None:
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
    await callback.message.answer(text, parse_mode="HTML", reply_markup=_menu_keyboard())
    await callback.answer()
