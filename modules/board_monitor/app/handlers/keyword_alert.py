"""User-facing Scan WTB keyword and source management."""
from __future__ import annotations

import re
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from app.database import (
    KeywordRule,
    KeywordRuleSource,
    KeywordSource,
    MonitoringIdentity,
    get_session_factory,
)
from app.handlers.ui import render_callback
from app.keyword_alert.service import (
    add_keyword_rule,
    add_keyword_source,
    attach_keyword_to_source,
    delete_keyword_rule,
)
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

router = Router(name="keyword_alert")
PUBLIC_LINK = re.compile(r"(?:https?://)?t\.me/([A-Za-z0-9_]+)(?:/[0-9]+)?")
PRIVATE_LINK = re.compile(r"(?:https?://)?t\.me/c/([0-9]+)(?:/[0-9]+)?")


class AddKeywordSource(StatesGroup):
    waiting_for_link = State()
    waiting_for_identity = State()


async def _get_user_plan(session, user_id: int):
    plan_name = await get_effective_plan(session, user_id)
    return plan_name, await get_plan(session, plan_name)


@router.message(Command("keyword_source_add"))
async def start_add_source(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    await state.clear()
    await state.set_state(AddKeywordSource.waiting_for_link)
    await message.answer(
        "📡 <b>Tambah grup/channel Scan WTB</b>\n"
        "Kirim link atau username grup/channel Telegram <b>publik</b> (contoh: <code>https://t.me/nama_grup</code>).\n"
        "<i>Catatan: Scan WTB hanya mendukung grup/channel publik.</i>",
        parse_mode="HTML",
    )


@router.message(AddKeywordSource.waiting_for_link)
async def receive_source_link(message: Message, state: FSMContext) -> None:
    user = message.from_user
    if message.chat.type != "private":
        await state.clear()
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    if user is None or not message.text:
        await message.answer("Kirim link sumber sebagai teks.")
        return
    value = message.text.strip()
    private = PRIVATE_LINK.search(value)
    public = PUBLIC_LINK.search(value)
    bare_username = re.fullmatch(r"@([A-Za-z][A-Za-z0-9_]{3,})", value)
    if private:
        await message.answer(
            "⚠️ <b>Hanya mendukung grup/channel publik.</b>\n"
            "Scan WTB tidak memantau grup atau channel privat. "
            "Kirim link publik seperti <code>https://t.me/nama_grup</code> atau <code>@nama_grup</code>.",
            parse_mode="HTML",
        )
        return
    elif public or bare_username:
        username = public.group(1) if public else bare_username.group(1)
        try:
            chat = await message.bot.get_chat(f"@{username}")
        except Exception:
            await message.answer("Sumber publik tidak dapat dikenali. Periksa kembali link-nya.")
            return
        chat_id = chat.id
        title = chat.title or f"@{username}"
    else:
        await message.answer("Format link tidak dikenali. Kirim link Telegram yang valid.")
        return

    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, user.id)
        if not plan.keyword_alert:
            await state.clear()
            await message.answer(f"Scan WTB belum diaktifkan untuk paket {plan_name.upper()}.")
            return
        current_count = await session.scalar(select(func.count()).select_from(KeywordSource).where(
            KeywordSource.owner_id == user.id,
            KeywordSource.is_active.is_(True),
        ))
        existing = await session.scalar(select(KeywordSource).where(
            KeywordSource.owner_id == user.id,
            KeywordSource.chat_id == chat_id,
        ))
        if (existing is None or not existing.is_active) and current_count >= plan.max_keyword_sources:
            await ensure_default_templates(session)
            limit_text = await render_message(session, "usage_limit", {
                "PLAN": plan_name.upper(),
                "CURRENT_COUNT": current_count,
                "USAGE_LIMIT": plan.max_keyword_sources,
            })
            await state.clear()
            await message.answer(limit_text, parse_mode="HTML")
            return
        identities = list((await session.scalars(select(MonitoringIdentity).where(
            MonitoringIdentity.is_active.is_(True),
            or_(
                MonitoringIdentity.identity_type == "system",
                MonitoringIdentity.owner_id == user.id,
            ),
        ).order_by(MonitoringIdentity.id))).all())

    if not identities:
        await state.clear()
        await message.answer("⚠️ Belum ada akun monitoring yang tersedia. Hubungi Owner.")
        return

    await state.update_data(
        keyword_chat_id=chat_id,
        keyword_chat_title=title,
        keyword_chat_username=username,
    )
    await state.set_state(AddKeywordSource.waiting_for_identity)
    rows = []
    for identity in identities:
        label = "🖥 System" if identity.identity_type == "system" else "👤 Akun pribadi"
        rows.append([InlineKeyboardButton(
            text=label,
            callback_data=f"keyword_identity:{identity.id}",
        )])
    rows.append([InlineKeyboardButton(text="✖️ Batal", callback_data="keyword_identity:cancel")])
    await message.answer(
        "Pilih akun Telegram yang akan memantau base channel ini:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(AddKeywordSource.waiting_for_identity, F.data.startswith("keyword_identity:"))
async def choose_keyword_identity(callback: CallbackQuery, state: FSMContext) -> None:
    user = callback.from_user
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.", show_alert=True)
        await state.clear()
        return
    action = (callback.data or "").split(":", 1)[1]
    if action == "cancel":
        await state.clear()
        await callback.answer("Dibatalkan.")
        if callback.message:
           await render_callback(callback, "Penambahan base channel dibatalkan.", parse_mode=None) 
        return
    if not action.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    data = await state.get_data()
    chat_id = data.get("keyword_chat_id")
    title = data.get("keyword_chat_title")
    username = data.get("keyword_chat_username")
    if not isinstance(chat_id, int) or not isinstance(title, str):
        await state.clear()
        await callback.answer("Sesi penambahan berakhir. Ulangi /keyword_source_add.", show_alert=True)
        return

    factory = get_session_factory()
    async with factory() as session:
        identity = await session.get(MonitoringIdentity, int(action))
        if identity is None or not identity.is_active or not (
            identity.identity_type == "system"
            or (identity.identity_type == "user" and identity.owner_id == user.id)
        ):
            await callback.answer("Akun monitoring tidak tersedia.", show_alert=True)
            return
        plan_name, plan = await _get_user_plan(session, user.id)
        if not plan.keyword_alert:
            await state.clear()
            await callback.answer("Scan WTB tidak aktif untuk paketmu.", show_alert=True)
            return
        current_count = await session.scalar(select(func.count()).select_from(KeywordSource).where(
            KeywordSource.owner_id == user.id,
            KeywordSource.is_active.is_(True),
        ))
        existing = await session.scalar(select(KeywordSource).where(
            KeywordSource.owner_id == user.id,
            KeywordSource.chat_id == chat_id,
        ))
        if (existing is None or not existing.is_active) and current_count >= plan.max_keyword_sources:
            await ensure_default_templates(session)
            limit_text = await render_message(session, "usage_limit", {
                "PLAN": plan_name.upper(),
                "CURRENT_COUNT": current_count,
                "USAGE_LIMIT": plan.max_keyword_sources,
            })
            await state.clear()
            if callback.message:
                await render_callback(callback, limit_text, parse_mode="HTML")
            await callback.answer()
            return
        source = await add_keyword_source(
            session, user.id, chat_id, title, identity.label, username
        )

    await state.clear()
    if callback.message:
        await render_callback(
            callback,
            "✅ <b>Base channel berhasil ditambahkan!</b>\n"
            f"ID sumber: <code>{source.id}</code>\n"
            f"Nama: <b>{html.escape(title)}</b>\n"
            f"Akun pemantau: <b>{'System' if identity.identity_type == 'system' else 'Akun pribadi'}</b>\n\n"
            "Semua keyword & banned word aktifmu otomatis berlaku di sumber ini.",
            parse_mode="HTML",
        )
    await callback.answer("Base channel ditambahkan.")


def _parse_keyword_input(raw_text: str) -> tuple[str, str]:
    """Parse optional whole:/exact: prefix to select whole_word vs substring mode."""
    cleaned = raw_text.strip()
    lowered = cleaned.casefold()
    for prefix in ("whole:", "exact:", "utuh:"):
        if lowered.startswith(prefix):
            return cleaned[len(prefix):].strip(), "substring"
    return cleaned, "substring"


@router.message(Command("keyword_add"))
async def add_keyword(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer(
            "Format:\n"
            "• <code>/keyword_add kata kunci</code> (otomatis sebagian & kata utuh)\n"
            "• <code>/banned_add kata terlarang</code> (abaikan chat jika mengandung kata ini)",
            parse_mode="HTML",
        )
        return
    keyword, match_mode = _parse_keyword_input(parts[1])
    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, user.id)
        if not plan.keyword_alert:
            await message.answer(f"Scan WTB belum diaktifkan untuk paket {plan_name.upper()}.")
            return
        current_count = await session.scalar(select(func.count()).select_from(KeywordRule).where(
            KeywordRule.owner_id == user.id,
            KeywordRule.is_banned.is_(False),
        ))
        existing = await session.scalar(select(KeywordRule).where(
            KeywordRule.owner_id == user.id,
            KeywordRule.normalized_keyword == " ".join(keyword.split()).casefold(),
        ))
        if existing is None and current_count >= plan.max_keywords:
            await ensure_default_templates(session)
            limit_text = await render_message(session, "usage_limit", {
                "PLAN": plan_name.upper(),
                "CURRENT_COUNT": current_count,
                "USAGE_LIMIT": plan.max_keywords,
            })
            await message.answer(limit_text, parse_mode="HTML")
            return
        try:
            rule = await add_keyword_rule(
                session, user.id, keyword, match_mode=match_mode, is_banned=False
            )
        except ValueError as exc:
            await message.answer(f"⚠️ {exc}")
            return
    mode_label = "Otomatis (sebagian & utuh)"
    await message.answer(
        f"✅ Keyword <b>{html.escape(rule.keyword)}</b> berhasil disimpan ({mode_label}). ID: <code>{rule.id}</code>\n"
        "Hubungkan ke satu atau beberapa base channel dengan /keyword_link.",
        parse_mode="HTML",
    )


@router.message(Command("banned_add"))
async def add_banned_keyword(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer(
            "Format: <code>/banned_add kata terlarang</code> (otomatis sebagian & kata utuh)",
            parse_mode="HTML",
        )
        return
    keyword, match_mode = _parse_keyword_input(parts[1])
    factory = get_session_factory()
    async with factory() as session:
        try:
            rule = await add_keyword_rule(
                session, user.id, keyword, match_mode=match_mode, is_banned=True
            )
        except ValueError as exc:
            await message.answer(f"⚠️ {exc}")
            return
    mode_label = "Otomatis (sebagian & utuh)"
    await message.answer(
        f"🚫 Banned keyword <b>{html.escape(rule.keyword)}</b> disimpan ({mode_label}). ID: <code>{rule.id}</code>\n"
        "Pesan yang mengandung kata ini tidak akan dikirim sebagai notifikasi meskipun cocok dengan keyword lain.",
        parse_mode="HTML",
    )


@router.message(Command("my_banned"))
async def list_banned_keywords(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        rules = list((await session.scalars(
            select(KeywordRule).where(
                KeywordRule.owner_id == message.from_user.id,
                KeywordRule.is_banned.is_(True),
            ).order_by(KeywordRule.id)
        )).all())
    if not rules:
        await message.answer("Belum ada banned keyword. Tambahkan dengan /banned_add.")
        return
    lines = []
    for rule in rules:
        mode_label = "Otomatis"
        status = "🟢 Aktif" if rule.is_active else "⏸ Nonaktif"
        lines.append(
            f"• <code>{rule.id}</code> — <b>{html.escape(rule.keyword)}</b> · {mode_label} · {status}"
        )
    await message.answer(
        "<b>🚫 Banned Keyword kamu</b>\n" + "\n".join(lines),
        parse_mode="HTML",
    )


@router.message(Command("banned_remove"))
async def remove_banned_keyword(message: Message) -> None:
    await remove_keyword(message)


@router.message(Command("keyword_link"))
async def link_keyword(message: Message) -> None:
    user = message.from_user
    parts = (message.text or "").split()
    if user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await message.answer(
            "Format: <code>/keyword_link ID_KEYWORD ID_SUMBER</code>\n"
            "Lihat ID melalui /my_keywords dan /my_keyword_sources.",
            parse_mode="HTML",
        )
        return
    factory = get_session_factory()
    async with factory() as session:
        try:
            await attach_keyword_to_source(session, user.id, int(parts[1]), int(parts[2]))
        except ValueError as exc:
            await message.answer(f"⚠️ {exc}")
            return
    await message.answer("🔗 Keyword berhasil dihubungkan ke base channel.")


@router.message(Command("my_keywords"))
async def list_keywords(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, message.from_user.id)
        rules = list((await session.scalars(
            select(KeywordRule).where(
                KeywordRule.owner_id == message.from_user.id,
                KeywordRule.is_banned.is_(False),
            )
            .order_by(KeywordRule.id)
        )).all())
        allowed_rule_ids = set()
        if plan.keyword_alert and plan.max_keywords > 0:
            allowed_rule_ids = {rule.id for rule in rules[:plan.max_keywords]}
        lines = []
        for rule in rules:
            source_count = await session.scalar(select(func.count()).select_from(KeywordRuleSource).where(
                KeywordRuleSource.rule_id == rule.id
            ))
            if not rule.is_active:
                status = "⏸ Nonaktif"
            elif not plan.keyword_alert:
                status = "⏸ Fitur tidak aktif di paket"
            elif rule.id not in allowed_rule_ids:
                status = f"⏸ Di luar kuota {plan.max_keywords} keyword"
            else:
                status = "🟢 Aktif"
            lines.append(
                f"• <code>{rule.id}</code> — <b>{html.escape(rule.keyword)}</b> · {status} · {source_count} sumber"
            )
    if not lines:
        await message.answer("Belum ada keyword. Tambahkan dengan /keyword_add.")
        return
    await message.answer(f"<b>Keyword kamu ({plan_name.upper()})</b>\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("my_keyword_sources"))
async def list_sources(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, message.from_user.id)
        sources = list((await session.scalars(
            select(KeywordSource).where(KeywordSource.owner_id == message.from_user.id)
            .order_by(KeywordSource.id)
        )).all())
        allowed_source_ids = set()
        if plan.keyword_alert and plan.max_keyword_sources > 0:
            active_sources = [item for item in sources if item.is_active]
            allowed_source_ids = {
                item.id for item in active_sources[:plan.max_keyword_sources]
            }
    if not sources:
        await message.answer("Belum ada base channel. Gunakan /keyword_source_add.")
        return
    lines = []
    for item in sources:
        if not item.is_active:
            status = "⏸ Nonaktif"
        elif not plan.keyword_alert:
            status = "⏸ Fitur tidak aktif di paket"
        elif item.id not in allowed_source_ids:
            status = f"⏸ Di luar kuota {plan.max_keyword_sources} sumber"
        else:
            status = "🟢 Dipantau"
        lines.append(
            f"• <code>{item.id}</code> — <b>{html.escape(item.chat_title)}</b> · {status} · "
            f"Akun: {'System' if item.monitoring_identity == 'system' else 'Pribadi'}"
        )
    await message.answer(
        f"<b>Base channel kamu ({plan_name.upper()})</b>\n" + "\n".join(lines),
        parse_mode="HTML",
    )


@router.message(Command("keyword_toggle"))
async def toggle_keyword(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[1].isdigit() or parts[2].lower() not in {"on", "off"}:
        await message.answer("Format: <code>/keyword_toggle ID_KEYWORD on|off</code>", parse_mode="HTML")
        return
    factory = get_session_factory()
    async with factory() as session:
        rule = await session.get(KeywordRule, int(parts[1]))
        if rule is None or rule.owner_id != message.from_user.id:
            await message.answer("Keyword tidak ditemukan.")
            return
        rule.is_active = parts[2].lower() == "on"
        await session.commit()
    await message.answer("Status keyword berhasil diubah.")



@router.message(Command("keyword_source_toggle"))
async def toggle_keyword_source(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) != 3 or not parts[1].isdigit() or parts[2].lower() not in {"on", "off"}:
        await message.answer(
            "Format: <code>/keyword_source_toggle ID_SUMBER on|off</code>",
            parse_mode="HTML",
        )
        return
    factory = get_session_factory()
    async with factory() as session:
        source = await session.get(KeywordSource, int(parts[1]))
        if source is None or source.owner_id != message.from_user.id:
            await message.answer("Base channel tidak ditemukan.")
            return
        should_activate = parts[2].lower() == "on"
        if should_activate and not source.is_active:
            plan_name, plan = await _get_user_plan(session, message.from_user.id)
            if not plan.keyword_alert:
                await message.answer(f"Scan WTB belum diaktifkan untuk paket {plan_name.upper()}.")
                return
            current_count = await session.scalar(select(func.count()).select_from(KeywordSource).where(
                KeywordSource.owner_id == message.from_user.id,
                KeywordSource.is_active.is_(True),
            ))
            if current_count >= plan.max_keyword_sources:
                await ensure_default_templates(session)
                limit_text = await render_message(session, "usage_limit", {
                    "PLAN": plan_name.upper(),
                    "CURRENT_COUNT": current_count,
                    "USAGE_LIMIT": plan.max_keyword_sources,
                })
                await message.answer(limit_text, parse_mode="HTML")
                return
        source.is_active = should_activate
        await session.commit()
    await message.answer("Status base channel berhasil diubah.")



@router.message(Command("keyword_remove"))
async def remove_keyword(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan Scan WTB hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/keyword_remove ID_KEYWORD</code>", parse_mode="HTML")
        return
    factory = get_session_factory()
    async with factory() as session:
        removed = await delete_keyword_rule(session, message.from_user.id, int(parts[1]))
    await message.answer("🗑 Keyword dan semua hubungannya berhasil dihapus." if removed else "Keyword tidak ditemukan.")


class KeywordQuickInput(StatesGroup):
    waiting_for_keyword = State()
    waiting_for_banned = State()


def _kw_back_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="↩ Menu Scan WTB", callback_data="menu:keywords")
    ]])


@router.callback_query(F.data == "kw_ui:add_source")
async def cb_kw_add_source(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    await state.set_state(AddKeywordSource.waiting_for_link)
    await render_callback(
        callback,
        "📡 <b>Tambah Sumber Scan WTB (Channel / Grup Publik)</b>\n\n"
        "Kirim username atau link publik:\n"
        "• <code>@nama_channel</code>\n"
        "• <code>https://t.me/nama_channel</code>\n\n"
        "<i>Hanya grup/channel publik yang didukung. Worker akan otomatis bergabung.</i>",
        parse_mode="HTML",
        reply_markup=_kw_back_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "kw_ui:add_kw")
async def cb_kw_add_keyword(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await state.set_state(KeywordQuickInput.waiting_for_keyword)
    await render_callback(
        callback,
        "🔑 <b>Tambah Keyword Scan WTB</b>\n\n"
        "Kirim kata kunci yang ingin dipantau:\n"
        "• <code>netflix</code> — cocok sebagian maupun kata utuh (tidak peka huruf besar/kecil)\n"
        "• Bisa banyak sekaligus dipisah koma: <code>netflix, nflx, ntflx</code>\n\n"
        "Kirim /cancel untuk batal.",
        parse_mode="HTML",
        reply_markup=_kw_back_markup(),
    )
    await callback.answer()


@router.callback_query(F.data == "kw_ui:add_banned")
async def cb_kw_add_banned(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await state.set_state(KeywordQuickInput.waiting_for_banned)
    await render_callback(
        callback,
        "🚫 <b>Tambah Banned Keyword Scan WTB</b>\n\n"
        "Kirim kata terlarang (jika pesan mengandung kata ini, notif diabaikan):\n"
        "• <code>murah</code> atau banyak sekaligus pisah koma: <code>murah, sold, closed</code>\n"
        "• Jika muncul bersama keyword, notifikasi otomatis dibatalkan.\n\n"
        "Kirim /cancel untuk batal.",
        parse_mode="HTML",
        reply_markup=_kw_back_markup(),
    )
    await callback.answer()


@router.message(KeywordQuickInput.waiting_for_keyword)
async def receive_quick_keyword(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await state.clear()
        return
    raw = (message.text or "").strip()
    if raw.lower() == "/cancel":
        await state.clear()
        await message.answer("Dibatalkan.", reply_markup=_kw_back_markup())
        return
    await state.clear()
    await _save_keyword_term(message, raw, is_banned=False)


@router.message(KeywordQuickInput.waiting_for_banned)
async def receive_quick_banned(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        await state.clear()
        return
    raw = (message.text or "").strip()
    if raw.lower() == "/cancel":
        await state.clear()
        await message.answer("Dibatalkan.", reply_markup=_kw_back_markup())
        return
    await state.clear()
    await _save_keyword_term(message, raw, is_banned=True)


async def _save_keyword_term(message: Message, raw_term: str, is_banned: bool) -> None:
    user = message.from_user
    if user is None:
        return
    # Support comma-separated batch input (e.g. "netflix, nflx, ntflx").
    raw_items = [part.strip() for part in raw_term.replace("\n", ",").split(",") if part.strip()]
    terms: list[tuple[str, str]] = []
    seen: set[str] = set()
    for part in raw_items:
        cleaned, match_mode = _parse_keyword_input(part)
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            terms.append((cleaned, match_mode))
    if not terms:
        await message.answer("Kata kunci tidak boleh kosong.", reply_markup=_kw_back_markup())
        return

    factory = get_session_factory()
    saved_rules = []
    skipped_limit = 0
    errors: list[str] = []
    linked_count = 0
    async with factory() as session:
        plan_name, plan = await _get_user_plan(session, user.id)
        if not plan.keyword_alert:
            await message.answer(
                f"Scan WTB belum diaktifkan untuk paket {plan_name.upper()}.",
                reply_markup=_kw_back_markup(),
            )
            return
        sources = []
        active_count = 0
        if not is_banned:
            sources = list((await session.scalars(
                select(KeywordSource).where(
                    KeywordSource.owner_id == user.id,
                    KeywordSource.is_active.is_(True),
                )
            )).all())
            active_count = await session.scalar(select(func.count()).select_from(KeywordRule).where(
                KeywordRule.owner_id == user.id,
                KeywordRule.is_active.is_(True),
                KeywordRule.is_banned.is_(False),
            )) or 0
        for cleaned, match_mode in terms:
            if not is_banned and active_count >= plan.max_keywords:
                skipped_limit += 1
                continue
            try:
                rule = await add_keyword_rule(
                    session, user.id, cleaned, match_mode=match_mode, is_banned=is_banned
                )
            except ValueError as exc:
                errors.append(f"{cleaned}: {exc}")
                continue
            saved_rules.append(rule)
            if not is_banned:
                active_count += 1
                for src in sources:
                    await attach_keyword_to_source(session, user.id, rule.id, src.id)
                linked_count = len(sources)

    if not saved_rules:
        if skipped_limit:
            await message.answer(
                f"Batas keyword paket {plan_name.upper()} sudah tercapai ({plan.max_keywords}).",
                reply_markup=_kw_back_markup(),
            )
        else:
            await message.answer(
                "⚠️ " + "\n".join(errors or ["Tidak ada kata kunci yang valid."]),
                reply_markup=_kw_back_markup(),
            )
        return

    label = "🚫 Banned" if is_banned else "🔑 Keyword"
    if len(saved_rules) == 1:
        r = saved_rules[0]
        summary = f"✅ {label} <b>{html.escape(r.keyword)}</b> (<code>#{r.id}</code>) tersimpan."
    else:
        items_str = ", ".join(f"<b>{html.escape(r.keyword)}</b>" for r in saved_rules)
        summary = f"✅ {len(saved_rules)} {label.lower()} tersimpan: {items_str}"
    notes: list[str] = []
    if not is_banned:
        if linked_count > 0:
            notes.append(f"🔗 Terhubung otomatis ke <b>{linked_count}</b> sumber aktif.")
        else:
            notes.append("<i>Tambahkan sumber lewat ➕ Tambah Sumber agar notif aktif.</i>")
    if skipped_limit:
        notes.append(f"⚠️ {skipped_limit} dilewati karena batas paket {plan_name.upper()} ({plan.max_keywords}).")
    if errors:
        notes.append("⚠️ " + "; ".join(html.escape(e) for e in errors))
    text = summary + ("\n" + "\n".join(notes) if notes else "")
    await message.answer(text, parse_mode="HTML", reply_markup=_kw_back_markup())


def _short_kw_label(value: str, limit: int = 24) -> str:
    clean = " ".join(value.split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


async def _render_sources_list(callback: CallbackQuery) -> None:
    factory = get_session_factory()
    async with factory() as session:
        rows = list((await session.scalars(
            select(KeywordSource).where(KeywordSource.owner_id == callback.from_user.id)
            .order_by(KeywordSource.id)
        )).all())
    kb_rows: list[list[InlineKeyboardButton]] = []
    if not rows:
        text = "<b>📋 Sumber Scan WTB</b>\n\nBelum ada sumber yang ditambahkan."
    else:
        text = "<b>📋 Sumber Scan WTB</b>\n\nPilih sumber untuk mengaktifkan, menonaktifkan, atau menghapus:"
        for r in rows:
            icon = "🟢" if r.is_active else "⏸"
            kb_rows.append([
                InlineKeyboardButton(
                    text=f"{icon} {_short_kw_label(r.chat_title, 26)}",
                    callback_data=f"kw_src:view:{r.id}",
                )
            ])
    kb_rows.append([InlineKeyboardButton(text="➕ Tambah Sumber", callback_data="kw_ui:add_source")])
    kb_rows.append([InlineKeyboardButton(text="↩ Menu Scan WTB", callback_data="menu:keywords")])
    await render_callback(callback, text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))


async def _render_rules_list(callback: CallbackQuery, *, is_banned: bool) -> None:
    factory = get_session_factory()
    async with factory() as session:
        rows = list((await session.scalars(
            select(KeywordRule).where(
                KeywordRule.owner_id == callback.from_user.id,
                KeywordRule.is_banned.is_(is_banned),
            ).order_by(KeywordRule.id)
        )).all())
    kind = "Banned Keyword" if is_banned else "Keyword"
    emoji = "🚫" if is_banned else "🔑"
    add_cb = "kw_ui:add_banned" if is_banned else "kw_ui:add_kw"
    add_label = "🚫 Tambah Banned" if is_banned else "➕ Tambah Keyword"
    kb_rows: list[list[InlineKeyboardButton]] = []
    if not rows:
        text = f"<b>{emoji} {kind} Scan WTB</b>\n\nBelum ada {kind.lower()} yang tersimpan."
    else:
        text = f"<b>{emoji} {kind} Scan WTB</b>\n\nPilih item untuk mengaktifkan, menonaktifkan, atau menghapus:"
        for r in rows:
            icon = "🟢" if r.is_active else "⏸"
            kb_rows.append([
                InlineKeyboardButton(
                    text=f"{icon} {_short_kw_label(r.keyword, 26)}",
                    callback_data=f"kw_rule:view:{r.id}",
                )
            ])
    kb_rows.append([InlineKeyboardButton(text=add_label, callback_data=add_cb)])
    kb_rows.append([InlineKeyboardButton(text="↩ Menu Scan WTB", callback_data="menu:keywords")])
    await render_callback(callback, text, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))


@router.callback_query(F.data == "kw_ui:list_sources")
async def cb_kw_list_sources(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await _render_sources_list(callback)
    await callback.answer()


@router.callback_query(F.data.startswith("kw_src:view:"))
async def cb_kw_source_view(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    source_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        src = await session.get(KeywordSource, source_id)
    if src is None or src.owner_id != callback.from_user.id:
        await callback.answer("Sumber tidak ditemukan.", show_alert=True)
        return
    status_label = "🟢 Aktif" if src.is_active else "⏸ Nonaktif"
    toggle_label = "⏸ Nonaktifkan" if src.is_active else "▶️ Aktifkan"
    username_line = f"@{html.escape(src.chat_username)}" if src.chat_username else f"<code>{src.chat_id}</code>"
    text = (
        f"<b>📡 Detail Sumber #{src.id}</b>\n\n"
        f"Nama: <b>{html.escape(src.chat_title)}</b>\n"
        f"Target: {username_line}\n"
        f"Status: <b>{status_label}</b>\n\n"
        "<i>Semua keyword dan banned word aktifmu otomatis berlaku di sumber ini.</i>"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=toggle_label, callback_data=f"kw_src:toggle:{src.id}"),
            InlineKeyboardButton(text="🗑 Hapus", callback_data=f"kw_src:del:{src.id}"),
        ],
        [InlineKeyboardButton(text="↩ Daftar Sumber", callback_data="kw_ui:list_sources")],
    ])
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("kw_src:toggle:"))
async def cb_kw_source_toggle(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    source_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        src = await session.get(KeywordSource, source_id)
        if src is None or src.owner_id != callback.from_user.id:
            await callback.answer("Sumber tidak ditemukan.", show_alert=True)
            return
        src.is_active = not src.is_active
        new_state = src.is_active
        await session.commit()
    await callback.answer("Sumber diaktifkan." if new_state else "Sumber dinonaktifkan.")
    await _render_sources_list(callback)


@router.callback_query(F.data.startswith("kw_src:del:"))
async def cb_kw_source_delete(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    source_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        src = await session.get(KeywordSource, source_id)
        if src is None or src.owner_id != callback.from_user.id:
            await callback.answer("Sumber tidak ditemukan.", show_alert=True)
            return
        await session.delete(src)
        await session.commit()
    await callback.answer("Sumber dihapus.")
    await _render_sources_list(callback)


@router.callback_query(F.data == "kw_ui:list_kw")
async def cb_kw_list_keywords(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await _render_rules_list(callback, is_banned=False)
    await callback.answer()


@router.callback_query(F.data == "kw_ui:list_banned")
async def cb_kw_list_banned(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await _render_rules_list(callback, is_banned=True)
    await callback.answer()


@router.callback_query(F.data.startswith("kw_rule:view:"))
async def cb_kw_rule_view(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    rule_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        rule = await session.get(KeywordRule, rule_id)
    if rule is None or rule.owner_id != callback.from_user.id:
        await callback.answer("Data tidak ditemukan.", show_alert=True)
        return
    kind = "Banned Keyword" if rule.is_banned else "Keyword"
    emoji = "🚫" if rule.is_banned else "🔑"
    status_label = "🟢 Aktif" if rule.is_active else "⏸ Nonaktif"
    toggle_label = "⏸ Nonaktifkan" if rule.is_active else "▶️ Aktifkan"
    back_cb = "kw_ui:list_banned" if rule.is_banned else "kw_ui:list_kw"
    text = (
        f"<b>{emoji} Detail {kind} #{rule.id}</b>\n\n"
        f"Kata: <b>{html.escape(rule.keyword)}</b>\n"
        f"Status: <b>{status_label}</b>\n"
        f"Cakupan: Berlaku di semua sumber aktif"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=toggle_label, callback_data=f"kw_rule:toggle:{rule.id}"),
            InlineKeyboardButton(text="🗑 Hapus", callback_data=f"kw_rule:del:{rule.id}"),
        ],
        [InlineKeyboardButton(text=f"↩ Daftar {kind}", callback_data=back_cb)],
    ])
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("kw_rule:toggle:"))
async def cb_kw_rule_toggle(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    rule_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        rule = await session.get(KeywordRule, rule_id)
        if rule is None or rule.owner_id != callback.from_user.id:
            await callback.answer("Data tidak ditemukan.", show_alert=True)
            return
        rule.is_active = not rule.is_active
        new_state = rule.is_active
        is_banned = rule.is_banned
        await session.commit()
    await callback.answer("Diaktifkan." if new_state else "Dinonaktifkan.")
    await _render_rules_list(callback, is_banned=is_banned)


@router.callback_query(F.data.startswith("kw_rule:del:"))
async def cb_kw_rule_delete(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    rule_id = int((callback.data or "").split(":")[2])
    factory = get_session_factory()
    async with factory() as session:
        is_banned = False
        rule = await session.get(KeywordRule, rule_id)
        if rule is None or rule.owner_id != callback.from_user.id:
            await callback.answer("Data tidak ditemukan.", show_alert=True)
            return
        is_banned = rule.is_banned
        await delete_keyword_rule(session, callback.from_user.id, rule_id)
    await callback.answer("Berhasil dihapus.")
    await _render_rules_list(callback, is_banned=is_banned)
