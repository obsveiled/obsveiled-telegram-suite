"""Force Join / Force Sub management for Owner & Admin plus user verification callback."""
from __future__ import annotations

from datetime import datetime, timezone
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.access_service import is_staff
from app.database import get_session_factory
from app.force_join_service import (
    add_force_join_channel,
    delete_force_join_channel,
    get_missing_force_join_channels,
    is_rule_active_now,
    list_all_force_join_channels,
    toggle_force_join_channel,
)
from app.handlers.ui import render_callback

router = Router(name="force_join")


class ForceJoinAdd(StatesGroup):
    waiting_for_input = State()


async def _ensure_staff(user_id: int | None) -> bool:
    if user_id is None:
        return False
    factory = get_session_factory()
    async with factory() as session:
        return await is_staff(session, user_id)


def _format_expiry(expires_at: datetime | None) -> str:
    if expires_at is None:
        return "Permanen"
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at.strftime("%d-%m-%Y %H:%M UTC")


def _management_keyboard(rows) -> InlineKeyboardMarkup:
    buttons = []
    for item in rows[:20]:
        toggle_label = f"⏸ Nonaktifkan #{item.id}" if item.is_active else f"▶️ Aktifkan #{item.id}"
        buttons.append([
            InlineKeyboardButton(text=toggle_label, callback_data=f"fj:toggle:{item.id}"),
            InlineKeyboardButton(text=f"🗑 Hapus #{item.id}", callback_data=f"fj:del:{item.id}"),
        ])
    buttons.append([InlineKeyboardButton(text="➕ Tambah Channel/Grup", callback_data="fj:add")])
    buttons.append([InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


async def _build_management_view() -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        rows = await list_all_force_join_channels(session)
    now = datetime.now(timezone.utc)
    lines = ["<b>🔒 Kelola Force Join / Sub</b>\n"]
    if not rows:
        lines.append("Belum ada channel/grup wajib yang dikonfigurasi.")
    else:
        for item in rows[:20]:
            active = is_rule_active_now(item, now)
            status = "🟢 Aktif" if active else ("⚪ Kedaluwarsa" if item.is_active else "⏸ Nonaktif")
            title = html.escape(item.title or item.chat_ref)
            lines.append(
                f"• #{item.id} <b>{title}</b> ({html.escape(item.chat_ref)})\n"
                f"  Status: {status} · Masa aktif: {_format_expiry(item.expires_at)}"
            )
    lines.append(
        "\n<i>Pastikan bot sudah dijadikan Admin di channel/grup agar pengecekan anggota berjalan.</i>"
    )
    return "\n".join(lines), _management_keyboard(rows)


@router.callback_query(F.data == "fj:check")
async def verify_force_join(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        if await is_staff(session, callback.from_user.id):
            missing = []
        else:
            missing = await get_missing_force_join_channels(
                callback.bot, session, callback.from_user.id
            )
    if missing:
        names = ", ".join(item.title or item.chat_ref for item in missing[:3])
        await callback.answer(
            f"Kamu belum bergabung ke: {names}.", show_alert=True
        )
        return
    await render_callback(
        callback,
        "✅ Terima kasih! Keanggotaan kamu sudah terverifikasi.\n"
        "Silakan lanjut menggunakan bot.",
        parse_mode=None,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Menu Utama", callback_data="suite:home")]
        ]),
    )
    await callback.answer("Terverifikasi!")


@router.message(Command("owner_forcejoin"))
async def open_force_join_cmd(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Force Join hanya dapat digunakan melalui chat pribadi.")
        return
    await state.clear()
    text, markup = await _build_management_view()
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data == "fj:open")
async def open_force_join_cb(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    await state.clear()
    text, markup = await _build_management_view()
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "fj:add")
async def start_add_force_join(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    await state.set_state(ForceJoinAdd.waiting_for_input)
    await render_callback(
        callback,
        "<b>➕ Tambah Force Join</b>\n\n"
        "Kirim format:\n"
        "<code>@username permanent</code>\n"
        "<code>@username 30</code> (durasi hari)\n"
        "<code>-1001234567890 14 https://t.me/+inviteLink</code>\n\n"
        "Kirim /cancel untuk batal.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩ Kembali", callback_data="fj:open")]
        ]),
    )
    await callback.answer()


@router.message(ForceJoinAdd.waiting_for_input)
async def receive_force_join_input(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        await state.clear()
        return
    if message.chat.type != "private":
        await state.clear()
        return
    raw = (message.text or "").strip()
    if raw.lower() == "/cancel":
        await state.clear()
        text, markup = await _build_management_view()
        await message.answer(text, parse_mode="HTML", reply_markup=markup)
        return

    parts = raw.split()
    if len(parts) < 2 or len(parts) > 3:
        await message.answer(
            "Format belum sesuai.\nContoh: <code>@channelku permanent</code> atau "
            "<code>@channelku 30</code>",
            parse_mode="HTML",
        )
        return

    chat_ref_raw, duration_raw = parts[0], parts[1].lower()
    explicit_invite = parts[2] if len(parts) == 3 else ""
    if duration_raw == "permanent":
        days = None
    elif duration_raw.isdigit():
        days = int(duration_raw)
    else:
        await message.answer("Durasi harus berupa angka hari atau <code>permanent</code>.", parse_mode="HTML")
        return

    chat_id = None
    title = chat_ref_raw
    warning_note = ""
    try:
        chat = await message.bot.get_chat(chat_ref_raw)
        chat_id = chat.id
        title = chat.title or chat_ref_raw
        if not explicit_invite and getattr(chat, "invite_link", None):
            explicit_invite = chat.invite_link
        try:
            me = await message.bot.get_me()
            bot_member = await message.bot.get_chat_member(chat.id, me.id)
            status = getattr(getattr(bot_member, "status", None), "value", getattr(bot_member, "status", ""))
            if str(status).lower() not in {"administrator", "creator"}:
                warning_note = "\n⚠️ Bot belum menjadi Admin di chat tersebut — cek anggota mungkin tidak akurat sampai bot diangkat Admin."
        except Exception:
            warning_note = "\n⚠️ Status admin bot tidak dapat diverifikasi di chat tersebut."
    except Exception:
        warning_note = "\n⚠️ Bot belum bisa membaca info chat tersebut (pastikan bot sudah masuk/Admin)."

    try:
        factory = get_session_factory()
        async with factory() as session:
            saved = await add_force_join_channel(
                session,
                chat_ref=chat_ref_raw,
                added_by=message.from_user.id,
                days=days,
                chat_id=chat_id,
                title=title,
                invite_url=explicit_invite,
            )
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}")
        return

    await state.clear()
    text, markup = await _build_management_view()
    await message.answer(
        f"✅ Force Join #{saved.id} (<b>{html.escape(saved.title)}</b>) ditambahkan.{warning_note}\n\n{text}",
        parse_mode="HTML",
        reply_markup=markup,
    )


@router.callback_query(F.data.startswith("fj:toggle:"))
async def toggle_force_join_cb(callback: CallbackQuery) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    rule_id_raw = (callback.data or "").split(":", 2)[2]
    if not rule_id_raw.isdigit():
        await callback.answer("ID tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        updated = await toggle_force_join_channel(session, int(rule_id_raw))
    if updated is None:
        await callback.answer("Aturan tidak ditemukan.", show_alert=True)
        return
    text, markup = await _build_management_view()
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Status diperbarui.")


@router.callback_query(F.data.startswith("fj:del:"))
async def delete_force_join_cb(callback: CallbackQuery) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    rule_id_raw = (callback.data or "").split(":", 2)[2]
    if not rule_id_raw.isdigit():
        await callback.answer("ID tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        removed = await delete_force_join_channel(session, int(rule_id_raw))
    if not removed:
        await callback.answer("Aturan tidak ditemukan.", show_alert=True)
        return
    text, markup = await _build_management_view()
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Aturan dihapus.")
