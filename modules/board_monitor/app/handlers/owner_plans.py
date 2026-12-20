"""Owner UI for plan limits, feature switches, and VIP subscriptions."""
from __future__ import annotations

from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.access_service import is_owner, is_staff
from app.database import TelegramUser, get_session_factory
from app.handlers.ui import render_callback
from app.template_service import render_message
from app.plan_service import (
    EDITABLE_FEATURES,
    EDITABLE_LIMITS,
    claim_vip_grant_event,
    get_plan,
    grant_vip,
    list_vip_subscriptions,
    revoke_vip,
    update_plan_value,
)

router = Router(name="owner_plans")


class PlanEdit(StatesGroup):
    waiting_for_value = State()


def _is_owner(user_id: int | None) -> bool:
    return is_owner(user_id)


async def _ensure_staff(user_id: int | None) -> bool:
    if user_id is None:
        return False
    factory = get_session_factory()
    async with factory() as session:
        return await is_staff(session, user_id)


def _plans_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Basic", callback_data="plan:select:basic"),
         InlineKeyboardButton(text="VIP", callback_data="plan:select:vip")],
        [InlineKeyboardButton(text="↩ Panel Owner", callback_data="owner:panel")],
    ])


def _settings_keyboard(plan_name: str) -> InlineKeyboardMarkup:
    rows = []
    fields = [
        ("max_boards", "Maks. Request Board"),
        ("max_keyword_sources", "Maks. base channel Keyword Alert"),
        ("max_keywords", "Maks. keyword"),
        ("allow_dm", "Notifikasi DM"),
        ("allow_groups", "Notifikasi grup"),
        ("allow_channels", "Notifikasi channel"),
        ("daily_digest", "Daily digest"),
        ("keyword_alert", "Fitur Keyword Alert"),
        ("request_board", "Fitur Request Board"),
    ]
    for field, label in fields:
        rows.append([InlineKeyboardButton(
            text=label, callback_data=f"plan:edit:{plan_name}:{field}"
        )])
    rows.append([InlineKeyboardButton(text="⬅️ Pilih paket", callback_data="plan:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _display_value(field: str, value) -> str:
    if field in EDITABLE_LIMITS:
        return str(value)
    return "Aktif" if value else "Nonaktif"


@router.message(Command("owner_plans"))
async def open_plan_manager(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    await state.clear()
    await message.answer(
        "<b>Pengaturan Paket</b>\nPilih paket yang ingin kamu atur. "
        "Semua perubahan berlaku langsung tanpa restart.",
        parse_mode="HTML",
        reply_markup=_plans_keyboard(),
    )


@router.callback_query(F.data.startswith("plan:"))
async def handle_plan_callback(callback: CallbackQuery, state: FSMContext) -> None:
    if not await _ensure_staff(callback.from_user.id):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Pengaturan Owner hanya dapat digunakan di chat pribadi.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "back":
        await state.clear()
        if callback.message:
            await callback.message.edit_text(
                "<b>Pengaturan Paket</b>\nPilih paket:", parse_mode="HTML",
                reply_markup=_plans_keyboard(),
            )
        await callback.answer()
        return
    if action == "select" and len(parts) == 3 and parts[2] in {"basic", "vip"}:
        plan_name = parts[2]
        factory = get_session_factory()
        async with factory() as session:
            plan = await get_plan(session, plan_name)
            values = [
                ("max_boards", "Request Board"),
                ("max_keyword_sources", "Base channel Keyword Alert"),
                ("max_keywords", "Keyword"),
                ("allow_dm", "Notifikasi DM"),
                ("allow_groups", "Notifikasi grup"),
                ("allow_channels", "Notifikasi channel"),
                ("daily_digest", "Daily digest"),
                ("keyword_alert", "Fitur Keyword Alert"),
                ("request_board", "Fitur Request Board"),
            ]
            summary = "\n".join(
                f"• {label}: <b>{_display_value(field, getattr(plan, field))}</b>"
                for field, label in values
            )
        await state.clear()
        if callback.message:
            await callback.message.edit_text(
                f"<b>Pengaturan {plan_name.upper()}</b>\n\n{summary}\n\n"
                "Pilih bagian yang ingin diubah:",
                parse_mode="HTML",
                reply_markup=_settings_keyboard(plan_name),
            )
        await callback.answer()
        return
    if action == "edit" and len(parts) == 4:
        plan_name, field = parts[2], parts[3]
        if plan_name not in {"basic", "vip"} or field not in EDITABLE_LIMITS | EDITABLE_FEATURES:
            await callback.answer("Pengaturan tidak valid.", show_alert=True)
            return
        await state.set_state(PlanEdit.waiting_for_value)
        await state.update_data(plan_name=plan_name, field=field)
        if callback.message:
            if field in EDITABLE_LIMITS:
                prompt = "Kirim angka limit baru (0 berarti dinonaktifkan/tidak mendapat kuota)."
            else:
                prompt = "Kirim <code>on</code> untuk aktif atau <code>off</code> untuk nonaktif."
            await render_callback(callback, prompt, parse_mode="HTML")
        await callback.answer()
        return
    await callback.answer()


@router.message(PlanEdit.waiting_for_value)
async def receive_plan_value(message: Message, state: FSMContext) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        await state.clear()
        return
    if message.chat.type != "private":
        await state.clear()
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    if not message.text:
        await message.answer("Kirim nilai sebagai teks.")
        return
    data = await state.get_data()
    plan_name, field = data.get("plan_name"), data.get("field")
    if plan_name not in {"basic", "vip"} or field not in EDITABLE_LIMITS | EDITABLE_FEATURES:
        await state.clear()
        await message.answer("Sesi pengaturan berakhir. Buka /owner_plans lagi.")
        return
    raw = message.text.strip().lower()
    try:
        if field in EDITABLE_LIMITS:
            value = int(raw)
        else:
            if raw not in {"on", "off"}:
                raise ValueError("Kirim hanya on atau off.")
            value = raw == "on"
        factory = get_session_factory()
        async with factory() as session:
            await update_plan_value(session, plan_name, field, value, message.from_user.id)
        await state.clear()
        await message.answer(
            f"✅ Pengaturan <b>{field}</b> untuk paket <b>{plan_name.upper()}</b> "
            f"berhasil diubah menjadi <b>{_display_value(field, value)}</b>.\n"
            "Perubahan langsung berlaku.",
            parse_mode="HTML",
            reply_markup=_plans_keyboard(),
        )
    except (ValueError, TypeError) as exc:
        await message.answer(f"⚠️ {exc} Coba kirim ulang nilainya.")


@router.message(Command("owner_vip"))
async def owner_grant_vip(message: Message) -> None:
    if not _is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[1].isdigit() or not (parts[2].isdigit() or parts[2].lower() == "permanent"):
        await message.answer(
            "Format: <code>/owner_vip ID_TELEGRAM DURASI_HARI</code>\n"
            "Atau: <code>/owner_vip ID_TELEGRAM permanent</code>",
            parse_mode="HTML",
        )
        return
    days = None if parts[2].lower() == "permanent" else int(parts[2])
    try:
        factory = get_session_factory()
        async with factory() as session:
            claimed = await claim_vip_grant_event(
                session,
                message.from_user.id,
                message.chat.id,
                message.message_id,
                int(parts[1]),
            )
            if not claimed:
                await message.answer(
                    "Perintah VIP ini sudah pernah diproses. Periksa status pengguna sebelum mengirim perintah baru."
                )
                return
            subscription = await grant_vip(session, int(parts[1]), days, message.from_user.id)
            target = await session.get(TelegramUser, int(parts[1]))
            expiry = (
                "Permanen" if subscription.expires_at is None
                else subscription.expires_at.strftime("%d-%m-%Y %H:%M UTC")
            )
            notification = await render_message(session, "vip_activated", {
                "ID": int(parts[1]),
                "NAME": target.first_name if target else "",
                "SURNAME": target.last_name if target else "",
                "NAMESURNAME": " ".join(part for part in (
                    target.first_name if target else "",
                    target.last_name if target else "",
                ) if part),
                "USERNAME": target.username if target and target.username else "",
                "LANG": target.language_code if target else "",
                "DATE": "",
                "TIME": "",
                "WEEKDAY": "",
                "MENTION": "",
                "GROUPNAME": "",
                "PLAN": "VIP",
                "VIP_EXPIRED_DATE": expiry,
            })
        delivery_note = "Notifikasi aktivasi dikirim ke DM pengguna."
        try:
            await message.bot.send_message(int(parts[1]), notification, parse_mode="HTML")
        except Exception:
            delivery_note = "VIP tersimpan, tetapi DM gagal dikirim. Minta pengguna membuka bot dengan /start."
        await message.answer(
            f"💎 VIP berhasil diberikan kepada <code>{parts[1]}</code>.\n"
            f"Masa aktif: <b>{expiry}</b>\n{delivery_note}",
            parse_mode="HTML",
        )
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}")


@router.message(Command("owner_unvip"))
async def owner_revoke_vip(message: Message) -> None:
    if not _is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/owner_unvip ID_TELEGRAM</code>", parse_mode="HTML")
        return
    factory = get_session_factory()
    async with factory() as session:
        removed = await revoke_vip(session, int(parts[1]))
    await message.answer(
        "VIP berhasil dicabut." if removed else "Pengguna tersebut tidak memiliki data VIP."
    )


@router.message(Command("owner_vips"))
async def owner_list_vips(message: Message) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    factory = get_session_factory()
    async with factory() as session:
        subscriptions = await list_vip_subscriptions(session)
    if not subscriptions:
        await message.answer("Belum ada data VIP.")
        return
    lines = ["<b>Daftar VIP</b>"]
    now = datetime.now(timezone.utc)
    for item in subscriptions[:50]:
        if item.expires_at is None:
            expiry = "Permanen"
            status = "🟢 Aktif"
        else:
            expires_at = item.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            expiry = expires_at.strftime("%d-%m-%Y %H:%M UTC")
            status = "🟢 Aktif" if expires_at > now else "⚪ Kedaluwarsa"
        lines.append(f"• <code>{item.user_id}</code> — {status} · {expiry}")
    if len(subscriptions) > 50:
        lines.append(f"… dan {len(subscriptions) - 50} lainnya.")
    await message.answer("\n".join(lines), parse_mode="HTML")
