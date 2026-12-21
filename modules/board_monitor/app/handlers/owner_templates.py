"""Owner-only Telegram UI for editing bot message templates."""
from __future__ import annotations

import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.access_service import is_staff
from app.database import get_session_factory
from app.handlers.ui import render_callback
from app.template_service import reset_template, save_template
from app.templates import TEMPLATE_SPECS, get_default_template, validate_template

router = Router(name="owner_message_templates")


class TemplateEdit(StatesGroup):
    waiting_for_body = State()
    waiting_for_confirmation = State()


async def _is_owner(user_id: int | None) -> bool:
    if user_id is None:
        return False
    factory = get_session_factory()
    async with factory() as session:
        return await is_staff(session, user_id)


def _catalog_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=spec.title, callback_data=f"tpl:edit:{key}")]
        for key, spec in TEMPLATE_SPECS.items()
    ]
    rows.append([InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _edit_keyboard(key: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💾 Simpan template", callback_data=f"tpl:save:{key}"),
            InlineKeyboardButton(text="↩️ Batal", callback_data="tpl:cancel"),
        ],
        [InlineKeyboardButton(text="♻️ Reset ke bawaan", callback_data=f"tpl:reset:{key}")],
    ])


@router.message(Command("owner_templates"))
async def open_template_manager(message: Message, state: FSMContext) -> None:
    if not await _is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Owner hanya dapat digunakan melalui chat pribadi.")
        return
    await state.clear()
    await message.answer(
        "<b>Pengaturan Wording Bot</b>\nPilih pesan yang ingin kamu ubah. "
        "Format HTML Telegram dan placeholder akan divalidasi sebelum disimpan.",
        reply_markup=_catalog_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data == "tpl:open")
async def open_template_catalog_cb(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _is_owner(callback.from_user.id):
        await callback.answer("Khusus Owner.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Pengaturan Owner hanya dapat digunakan di chat pribadi.", show_alert=True)
        return
    await state.clear()
    await render_callback(
        callback,
        "<b>📝 Pengaturan Wording Bot</b>\nPilih pesan yang ingin kamu ubah. "
        "Format HTML Telegram dan placeholder akan divalidasi sebelum disimpan.",
        reply_markup=_catalog_keyboard(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("tpl:"))
async def handle_template_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _is_owner(callback.from_user.id):
        await callback.answer("Khusus Owner.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Pengaturan Owner hanya dapat digunakan di chat pribadi.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) < 2:
        await callback.answer()
        return

    action = parts[1]
    key = parts[2] if len(parts) > 2 else ""

    if action == "cancel":
        await state.clear()
        await callback.answer("Dibatalkan.")
        if callback.message:
            await callback.message.edit_text("Pengubahan template dibatalkan.")
        return

    if key not in TEMPLATE_SPECS:
        await callback.answer("Template tidak ditemukan.", show_alert=True)
        return

    if action == "edit":
        await state.clear()
        await state.update_data(template_key=key)
        await state.set_state(TemplateEdit.waiting_for_body)
        spec = TEMPLATE_SPECS[key]
        if callback.message:
            await render_callback(
                callback,
                f"<b>{spec.title}</b>\n{spec.description}\n\n"
                "Kirim seluruh teks pesan yang baru. Kamu boleh memakai HTML Telegram "
                "dan placeholder yang tersedia.\n\n"
                f"<b>Template bawaan:</b>\n<pre>{html.escape(get_default_template(key))}</pre>",
                parse_mode="HTML",
            )
        await callback.answer()
        return

    if action == "reset":
        factory = get_session_factory()
        async with factory() as session:
            await reset_template(session, key)
        await state.clear()
        await callback.answer("Template dikembalikan ke bawaan.")
        if callback.message:
            await render_callback(
                callback,
                f"♻️ Template <b>{TEMPLATE_SPECS[key].title}</b> sudah dikembalikan ke bawaan.",
                parse_mode="HTML",
            )
        return

    if action == "save":
        data = await state.get_data()
        if (
            await state.get_state() != TemplateEdit.waiting_for_confirmation.state
            or data.get("template_key") != key
            or not data.get("pending_body")
        ):
            await callback.answer("Tidak ada perubahan yang menunggu disimpan.", show_alert=True)
            return
        factory = get_session_factory()
        async with factory() as session:
            await save_template(session, key, data["pending_body"], callback.from_user.id)
        await state.clear()
        await callback.answer("Template berhasil disimpan.")
        if callback.message:
            await render_callback(
                callback,
                f"✅ Template <b>{TEMPLATE_SPECS[key].title}</b> berhasil disimpan.",
                parse_mode="HTML",
            )
        return

    await callback.answer()


@router.message(TemplateEdit.waiting_for_body)
async def receive_template_body(message: Message, state: FSMContext) -> None:
    if not await _is_owner(message.from_user.id if message.from_user else None):
        await state.clear()
        return
    if message.chat.type != "private":
        await state.clear()
        await message.answer("Pengaturan Owner hanya dapat digunakan melalui chat pribadi.")
        return
    if message.text is None:
        await message.answer("Kirim template sebagai teks, bukan foto atau dokumen.")
        return

    data = await state.get_data()
    key = data.get("template_key")
    if key not in TEMPLATE_SPECS:
        await state.clear()
        await message.answer("Sesi pengaturan berakhir. Buka /owner_templates lagi.")
        return

    errors = validate_template(key, message.text)
    if errors:
        await message.answer(
            "⚠️ Template belum bisa disimpan:\n• " + "\n• ".join(errors)
            + "\n\nSilakan kirim ulang seluruh template.",
        )
        return

    await state.update_data(pending_body=message.text)
    await state.set_state(TemplateEdit.waiting_for_confirmation)
    await message.answer(
        "<b>Preview template</b>\nPeriksa tampilannya. Placeholder ditampilkan apa adanya. "
        "Jika sudah sesuai, tekan Simpan template.",
        parse_mode="HTML",
    )
    await message.answer(
        message.text,
        parse_mode="HTML",
        reply_markup=_edit_keyboard(key),
    )
