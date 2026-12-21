"""Separate per-feature notification destination panels (List -> Detail + styled buttons)."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app.database import BoardNotificationRoute, NotificationDestination, RequestBoard, UserNotificationPreference, get_session_factory
from app.handlers.ui import render_callback, short_label, styled_button
from app.plan_service import get_effective_plan, get_plan

router = Router(name="notification_destinations")

VALID_MODES = {
    "dm_only": "💬 DM Saja",
    "group_only": "👥 Grup/Channel Saja",
    "both": "🔁 DM + Grup/Channel",
}

MODULE_LABELS = {
    "request_board": "📌 Board Monitor",
    "keyword_alert": "🔎 Scan WTB",
}


class DestinationAddStates(StatesGroup):
    waiting_target = State()


async def _get_module_mode(session, owner_id: int, module: str) -> str:
    pref = await session.get(UserNotificationPreference, owner_id)
    if pref is None:
        return "dm_only"
    raw = pref.board_delivery_mode if module == "request_board" else pref.wtb_delivery_mode
    mode = raw or pref.delivery_mode or "dm_only"
    return mode if mode in VALID_MODES else "dm_only"


async def _set_module_mode(session, owner_id: int, module: str, mode: str) -> str:
    if mode not in VALID_MODES:
        mode = "dm_only"
    pref = await session.get(UserNotificationPreference, owner_id)
    now = datetime.now(timezone.utc)
    if pref is None:
        pref = UserNotificationPreference(
            owner_id=owner_id,
            delivery_mode="dm_only",
            board_delivery_mode=mode if module == "request_board" else "dm_only",
            wtb_delivery_mode=mode if module == "keyword_alert" else "dm_only",
            updated_at=now,
        )
        session.add(pref)
    else:
        if module == "request_board":
            pref.board_delivery_mode = mode
        else:
            pref.wtb_delivery_mode = mode
        pref.updated_at = now
    await session.commit()
    return mode


async def _build_hub_view(owner_id: int) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        board_mode = await _get_module_mode(session, owner_id, "request_board")
        wtb_mode = await _get_module_mode(session, owner_id, "keyword_alert")
        items = list((await session.scalars(
            select(NotificationDestination).where(
                NotificationDestination.owner_id == owner_id,
                NotificationDestination.is_active.is_(True),
            )
        )).all())
    board_groups = sum(1 for x in items if x.module in {"request_board", "all"})
    wtb_groups = sum(1 for x in items if x.module in {"keyword_alert", "all"})
    text = (
        "<b>📍 Tujuan Notifikasi</b>\n\n"
        f"• <b>📌 Board Monitor</b>: {VALID_MODES[board_mode]} ({board_groups} aktif)\n"
        f"• <b>🔎 Scan WTB</b>: {VALID_MODES[wtb_mode]} ({wtb_groups} aktif)\n\n"
        "<i>Pilih fitur yang ingin diatur:</i>"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [styled_button("📌 Tujuan Board Monitor", callback_data="dest:mod:request_board", style="primary")],
        [styled_button("🔎 Tujuan Scan WTB", callback_data="dest:mod:keyword_alert", style="primary")],
        [styled_button("↩ Menu Utama", callback_data="suite:home")],
    ])
    return text, markup


async def _build_module_view(owner_id: int, module: str) -> tuple[str, InlineKeyboardMarkup]:
    if module not in MODULE_LABELS:
        module = "request_board"
    factory = get_session_factory()
    async with factory() as session:
        plan_name = await get_effective_plan(session, owner_id)
        plan = await get_plan(session, plan_name)
        mode = await _get_module_mode(session, owner_id, module)
        items = list((await session.scalars(
            select(NotificationDestination)
            .where(
                NotificationDestination.owner_id == owner_id,
                NotificationDestination.module.in_((module, "all")),
            )
            .order_by(NotificationDestination.id)
        )).all())

    label = MODULE_LABELS[module]
    if module == "request_board":
        lines = [
            "<b>📋 Daftar Grup / Channel Board</b>",
            "<i>Kelola daftar grup/channel di sini. Untuk memilih board mana kirim ke grup mana atau ke DM, atur di dalam <b>Detail Board → 📍 Tujuan Notif</b>.</i>\n",
        ]
        kb_rows: list[list[InlineKeyboardButton]] = []
    else:
        lines = [
            f"<b>📍 Tujuan Notif — {label}</b>",
            f"Mode kirim: <b>{VALID_MODES[mode]}</b>\n",
        ]
        kb_rows = [
            [
                styled_button(
                    "DM Saja",
                    callback_data=f"dest:mode:{module}:dm_only",
                    style="success" if mode == "dm_only" else None,
                ),
                styled_button(
                    "Grup Saja",
                    callback_data=f"dest:mode:{module}:group_only",
                    style="success" if mode == "group_only" else None,
                ),
                styled_button(
                    "Keduanya",
                    callback_data=f"dest:mode:{module}:both",
                    style="success" if mode == "both" else None,
                ),
            ]
        ]

    if not items:
        lines.append(
            "<i>Belum ada grup/channel khusus untuk fitur ini.</i>\n"
            "Pastikan <b>bot sudah join</b> ke grup/channel & punya izin kirim pesan."
        )
    else:
        lines.append("<i>Pilih grup/channel untuk aktifkan/nonaktifkan atau hapus:</i>")
        for item in items:
            permitted = (
                item.destination_type == "group" and plan.allow_groups
            ) or (
                item.destination_type == "channel" and plan.allow_channels
            )
            icon = "🟢" if (item.is_active and permitted) else "⏸"
            kind = "Grup" if item.destination_type == "group" else "Ch"
            kb_rows.append([
                styled_button(
                    f"{icon} {short_label(item.chat_title, 20)} · {kind}",
                    callback_data=f"dest:view:{module}:{item.id}",
                )
            ])

    if module != "request_board" and mode == "group_only" and not any(item.is_active for item in items):
        lines.append("\n⚠️ <i>Mode Grup Saja aktif, tapi belum ada grup/channel aktif.</i>")

    kb_rows.append([
        styled_button("➕ Tambah Grup / Channel", callback_data=f"dest:add:{module}", style="success"),
    ])
    kb_rows.append([
        styled_button("↩ Kembali", callback_data="menu:boards" if module == "request_board" else "menu:keywords"),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


async def _build_dest_detail_view(
    owner_id: int, module: str, dest_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(NotificationDestination, dest_id)
        if item is None or item.owner_id != owner_id:
            return (
                "Tujuan tidak ditemukan.",
                InlineKeyboardMarkup(inline_keyboard=[
                    [styled_button("↩ Kembali", callback_data=f"dest:mod:{module}")]
                ]),
            )
        plan_name = await get_effective_plan(session, owner_id)
        plan = await get_plan(session, plan_name)
        permitted = (
            item.destination_type == "group" and plan.allow_groups
        ) or (
            item.destination_type == "channel" and plan.allow_channels
        )
        if not item.is_active:
            status = "⏸ Nonaktif"
        elif not permitted:
            status = "⏸ Dibatasi paket"
        else:
            status = "🟢 Aktif"
        title = item.chat_title
        kind = "Grup" if item.destination_type == "group" else "Channel"
        is_active = item.is_active
        scope = "Umum (lama)" if item.module == "all" else MODULE_LABELS.get(item.module, item.module)
    text = (
        f"<b>📍 {html.escape(title)}</b>\n\n"
        f"Tipe: <b>{kind}</b>\n"
        f"Fitur: <b>{scope}</b>\n"
        f"Status: {status}"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [
            styled_button(
                "⏸ Nonaktifkan" if is_active else "▶️ Aktifkan",
                callback_data=f"dest:toggle:{module}:{dest_id}",
                style=None if is_active else "success",
            ),
            styled_button("🗑 Hapus", callback_data=f"dest:del_ask:{module}:{dest_id}", style="danger"),
        ],
        [styled_button("↩ Kembali", callback_data=f"dest:mod:{module}")],
    ])
    return text, markup


_PUBLIC_CHAT_RE = re.compile(r"^(?:https?://)?t\.me/([A-Za-z0-9_]+)(?:/\d+)?/?$", re.IGNORECASE)
_PRIVATE_LINK_RE = re.compile(r"(?:https?://)?t\.me/c/([0-9]+)(?:/\d+)?", re.IGNORECASE)
_INVITE_LINK_RE = re.compile(r"(?:https?://)?t\.me/(?:\+|joinchat/)", re.IGNORECASE)


async def _resolve_target_chat(message: Message, raw_target: str):
    """Accept forward, t.me link, t.me/c/... link, @username, username, or numeric ID."""
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat is not None:
        return await message.bot.get_chat(fwd_chat.id), None

    cleaned = raw_target.strip()
    if not cleaned:
        return None, "Kirim link grup/channel (<code>t.me/...</code>), <code>@username</code>, atau forward 1 pesan dari grup/channel tersebut."

    if _INVITE_LINK_RE.search(cleaned):
        return (
            None,
            "Link undangan privat (<code>t.me/+...</code>) tidak bisa dibaca bot.\n"
            "Solusinya: <b>forward 1 pesan</b> dari grup/channel itu ke sini, atau kirim <b>link salah satu pesan</b> (<code>t.me/c/...</code>).",
        )

    candidates: list[str | int] = []
    priv = _PRIVATE_LINK_RE.search(cleaned)
    pub = _PUBLIC_CHAT_RE.match(cleaned)
    if priv:
        candidates.append(int(f"-100{priv.group(1)}"))
    elif pub:
        candidates.append(f"@{pub.group(1)}")
    elif cleaned.lstrip("-").isdigit():
        num = abs(int(cleaned))
        # Try exact first, then supergroup -100 prefix, then negative group ID
        candidates.append(int(cleaned))
        if not cleaned.startswith("-100"):
            candidates.append(int(f"-100{num}"))
        if not cleaned.startswith("-"):
            candidates.append(-num)
    else:
        uname = cleaned if cleaned.startswith("@") else f"@{cleaned.lstrip('@')}"
        candidates.append(uname)

    seen = set()
    for ref in candidates:
        if ref in seen:
            continue
        seen.add(ref)
        try:
            chat = await message.bot.get_chat(ref)
            return chat, None
        except Exception:
            continue
    return (
        None,
        "Grup/channel tidak bisa diakses. Pastikan <b>bot sudah join</b> ke sana, lalu kirim:\n"
        "• <code>@username</code> atau <code>https://t.me/username</code> (publik)\n"
        "• Link 1 pesan (<code>t.me/c/...</code>) atau <b>forward 1 pesan</b> dari grup/channel (privat).",
    )


async def _register_destination(
    message: Message,
    owner_id: int,
    raw_target: str,
    module: str = "request_board",
) -> tuple[bool, str]:
    if module not in MODULE_LABELS:
        module = "request_board"
    chat, err = await _resolve_target_chat(message, raw_target)
    if err is not None or chat is None:
        return False, err or "Grup/channel tidak bisa diakses."
    try:
        chat_type = chat.type.value if hasattr(chat.type, "value") else str(chat.type)
        if chat_type in {"group", "supergroup"}:
            destination_type = "group"
        elif chat_type == "channel":
            destination_type = "channel"
        else:
            return False, "Tujuan harus berupa grup atau channel Telegram."
        member = await message.bot.get_chat_member(chat.id, message.bot.id)
        member_status = member.status.value if hasattr(member.status, "value") else str(member.status)
        if destination_type == "channel":
            can_send = member_status in {"creator", "administrator"} and (
                member_status == "creator" or getattr(member, "can_post_messages", False)
            )
        else:
            can_send = member_status in {"creator", "administrator", "member"} and (
                member_status != "restricted" or getattr(member, "can_send_messages", False)
            )
        if not can_send:
            return False, "Bot belum punya izin mengirim pesan di grup/channel itu."
    except Exception:
        return (
            False,
            "Grup/channel tidak bisa diakses. Pastikan username/ID benar dan <b>bot sudah join</b> ke sana.",
        )

    factory = get_session_factory()
    async with factory() as session:
        plan_name = await get_effective_plan(session, owner_id)
        plan = await get_plan(session, plan_name)
        permitted = plan.allow_groups if destination_type == "group" else plan.allow_channels
        if not permitted:
            return False, f"Paket {plan_name.upper()} belum mengizinkan notifikasi ke {destination_type}."
        destination = await session.scalar(select(NotificationDestination).where(
            NotificationDestination.owner_id == owner_id,
            NotificationDestination.chat_id == chat.id,
            NotificationDestination.module == module,
        ))
        if destination is None:
            destination = NotificationDestination(
                owner_id=owner_id,
                chat_id=chat.id,
                chat_title=chat.title or str(chat.id),
                destination_type=destination_type,
                module=module,
                is_active=True,
            )
            session.add(destination)
        else:
            destination.chat_title = chat.title or str(chat.id)
            destination.destination_type = destination_type
            destination.is_active = True
        await session.commit()
        await session.refresh(destination)

    kind = "Grup" if destination_type == "group" else "Channel"
    return (
        True,
        f"✅ <b>Tujuan {MODULE_LABELS[module]} ditambahkan!</b>\n"
        f"Nama: <b>{html.escape(destination.chat_title)}</b> ({kind})",
    )


@router.callback_query(F.data == "dest:panel")
async def cb_dest_panel(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    await state.clear()
    text, markup = await _build_hub_view(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("dest:mod:"))
async def cb_dest_mod(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    module = (callback.data or "").split(":", 2)[2]
    if module not in MODULE_LABELS:
        await callback.answer("Fitur tidak valid.", show_alert=True)
        return
    await state.clear()
    text, markup = await _build_module_view(callback.from_user.id, module)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("dest:view:"))
async def cb_dest_view(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in MODULE_LABELS or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    text, markup = await _build_dest_detail_view(callback.from_user.id, parts[2], int(parts[3]))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("dest:mode:"))
async def cb_dest_mode(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in MODULE_LABELS or parts[3] not in VALID_MODES:
        await callback.answer("Mode tidak valid.", show_alert=True)
        return
    module, mode = parts[2], parts[3]
    factory = get_session_factory()
    async with factory() as session:
        await _set_module_mode(session, callback.from_user.id, module, mode)
    text, markup = await _build_module_view(callback.from_user.id, module)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer(f"{MODULE_LABELS[module]}: {VALID_MODES[mode]}")


@router.callback_query(F.data.startswith("dest:add:"))
async def cb_dest_add(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    module = (callback.data or "").split(":", 2)[2]
    if module not in MODULE_LABELS:
        await callback.answer("Fitur tidak valid.", show_alert=True)
        return
    await state.set_state(DestinationAddStates.waiting_target)
    await state.update_data(dest_module=module)
    await render_callback(
        callback,
        f"<b>➕ Tambah Grup / Channel — {MODULE_LABELS[module]}</b>\n\n"
        "Pastikan <b>bot sudah ditambahkan (join)</b> ke grup/channel tujuan dan punya izin kirim pesan.\n\n"
        "Kirim salah satu ini:\n"
        "• Link/username publik: <code>@username</code> atau <code>https://t.me/username</code>\n"
        "• Grup/channel privat: <b>forward 1 pesan</b> dari sana ke chat ini atau kirim link pesannya (<code>t.me/c/...</code>)",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [styled_button("↩ Batal", callback_data=f"dest:mod:{module}")],
        ]),
    )
    await callback.answer()


@router.message(DestinationAddStates.waiting_target)
async def handle_dest_target(message: Message, state: FSMContext) -> None:
    if message.from_user is None or message.chat.type != "private":
        return
    raw_text = (message.text or "").strip()
    if not getattr(message, "forward_from_chat", None) and raw_text.startswith("/"):
        await state.clear()
        return
    data = await state.get_data()
    module = data.get("dest_module") or "request_board"
    ok, msg = await _register_destination(message, message.from_user.id, raw_text, module)
    if ok:
        await state.clear()
        text, markup = await _build_module_view(message.from_user.id, module)
        await message.answer(msg, parse_mode="HTML")
        await message.answer(text, parse_mode="HTML", reply_markup=markup)
    else:
        await message.answer(
            msg,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [styled_button("↩ Batal", callback_data=f"dest:mod:{module}")],
            ]),
        )


@router.callback_query(F.data.startswith("dest:toggle:"))
async def cb_dest_toggle(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in MODULE_LABELS or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    module, raw_id = parts[2], parts[3]
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(NotificationDestination, int(raw_id))
        if item is None or item.owner_id != callback.from_user.id:
            await callback.answer("Tujuan tidak ditemukan.", show_alert=True)
            return
        item.is_active = not item.is_active
        new_state = item.is_active
        await session.commit()
    text, markup = await _build_dest_detail_view(callback.from_user.id, module, int(raw_id))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Diaktifkan." if new_state else "Dinonaktifkan.")


@router.callback_query(F.data.startswith("dest:del_ask:"))
async def cb_dest_del_ask(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in MODULE_LABELS or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    module, raw_id = parts[2], parts[3]
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(NotificationDestination, int(raw_id))
        if item is None or item.owner_id != callback.from_user.id:
            await callback.answer("Tujuan tidak ditemukan.", show_alert=True)
            return
        title = item.chat_title
    await render_callback(
        callback,
        f"Hapus tujuan notifikasi <b>{html.escape(title)}</b> dari {MODULE_LABELS[module]}?",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                styled_button("🗑 Ya, Hapus", callback_data=f"dest:del:{module}:{raw_id}", style="danger"),
                styled_button("↩ Batal", callback_data=f"dest:view:{module}:{raw_id}"),
            ]
        ]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dest:del:"))
async def cb_dest_del(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in MODULE_LABELS or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    module, raw_id = parts[2], parts[3]
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(NotificationDestination, int(raw_id))
        if item is None or item.owner_id != callback.from_user.id:
            await callback.answer("Tujuan tidak ditemukan.", show_alert=True)
            return
        await session.delete(item)
        await session.commit()
    text, markup = await _build_module_view(callback.from_user.id, module)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Tujuan dihapus.")


@router.message(Command("destination_add"))
async def add_destination(message: Message) -> None:
    user = message.from_user
    if user is None or message.chat.type != "private":
        await message.answer("Pengaturan tujuan notifikasi hanya dapat dikelola melalui chat pribadi bot.")
        return
    text, markup = await _build_hub_view(user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("my_destinations"))
async def list_destinations(message: Message) -> None:
    if message.from_user is None or message.chat.type != "private":
        await message.answer("Pengaturan tujuan notifikasi hanya dapat dikelola melalui chat pribadi bot.")
        return
    text, markup = await _build_hub_view(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.message(Command("destination_remove"))
async def remove_destination(message: Message) -> None:
    if message.from_user is None or message.chat.type != "private":
        await message.answer("Pengaturan tujuan notifikasi hanya dapat dikelola melalui chat pribadi bot.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/destination_remove ID_TUJUAN</code>", parse_mode="HTML")
        return
    factory = get_session_factory()
    async with factory() as session:
        item = await session.get(NotificationDestination, int(parts[1]))
        if item is None or item.owner_id != message.from_user.id:
            await message.answer("Tujuan tidak ditemukan.")
            return
        await session.delete(item)
        await session.commit()
    await message.answer("Tujuan notifikasi dihapus.")


# ---------------------------------------------------------------------------
# Per-board custom notification routing (bdest:*)
# ---------------------------------------------------------------------------

async def _build_board_route_view(
    owner_id: int, board_id: int
) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != owner_id:
            return (
                "Board tidak ditemukan.",
                InlineKeyboardMarkup(inline_keyboard=[
                    [styled_button("↩ Daftar Board", callback_data="board_list")]
                ]),
            )
        destinations = list((await session.scalars(
            select(NotificationDestination).where(
                NotificationDestination.owner_id == owner_id,
                NotificationDestination.is_active.is_(True),
                NotificationDestination.module.in_(("request_board", "all")),
            ).order_by(NotificationDestination.id)
        )).all())
        routes = list((await session.scalars(
            select(BoardNotificationRoute).where(BoardNotificationRoute.board_id == board_id)
        )).all())
        board_name = board.source_name or "Request Board"

    dm_on = any(r.target_type == "dm" for r in routes)
    selected_dest_ids = {
        r.destination_id for r in routes if r.target_type == "destination" and r.destination_id is not None
    }
    mode_note = (
        "<i>Belum ada pilihan khusus — saat ini ikut default Board Monitor.</i>"
        if not routes
        else "<i>Aktifkan kombinasi tujuan yang diinginkan untuk board ini:</i>"
    )
    kb_rows: list[list[InlineKeyboardButton]] = [
        [styled_button(
            ("✅ " if dm_on else "") + "💬 DM Bot",
            callback_data=f"bdest:dm:{board_id}",
            style="success" if dm_on else None,
        )]
    ]
    for dest in destinations:
        is_on = dest.id in selected_dest_ids
        kind = "Grup" if dest.destination_type == "group" else "Ch"
        kb_rows.append([styled_button(
            ("✅ " if is_on else "") + f"👥 {short_label(dest.chat_title, 20)} ({kind})",
            callback_data=f"bdest:grp:{board_id}:{dest.id}",
            style="success" if is_on else None,
        )])
    if routes:
        kb_rows.append([
            styled_button("♻️ Reset ke Default", callback_data=f"bdest:reset:{board_id}"),
        ])
    kb_rows.append([
        styled_button("➕ Tambah Grup / Ch", callback_data="dest:add:request_board", style="primary"),
        styled_button("↩ Detail Board", callback_data=f"board_view:{board_id}"),
    ])
    text = (
        f"<b>📍 Tujuan Notif Board</b>\n"
        f"Board: <b>{html.escape(board_name)}</b>\n\n"
        f"{mode_note}"
    )
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.callback_query(F.data.startswith("bdest:view:"))
async def cb_bdest_view(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    text, markup = await _build_board_route_view(callback.from_user.id, int(raw_id))
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data.startswith("bdest:dm:"))
async def cb_bdest_toggle_dm(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        existing = await session.scalar(select(BoardNotificationRoute).where(
            BoardNotificationRoute.board_id == board_id,
            BoardNotificationRoute.target_type == "dm",
            BoardNotificationRoute.destination_id.is_(None),
        ))
        if existing is not None:
            await session.delete(existing)
            msg = "DM Bot dimatikan untuk board ini."
        else:
            session.add(BoardNotificationRoute(
                board_id=board_id, target_type="dm", destination_id=None
            ))
            msg = "DM Bot diaktifkan untuk board ini."
        await session.commit()
    text, markup = await _build_board_route_view(callback.from_user.id, board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer(msg)


@router.callback_query(F.data.startswith("bdest:grp:"))
async def cb_bdest_toggle_grp(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or not parts[2].isdigit() or not parts[3].isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id, dest_id = int(parts[2]), int(parts[3])
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        dest = await session.get(NotificationDestination, dest_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        if dest is None or dest.owner_id != callback.from_user.id:
            await callback.answer("Grup/channel tidak ditemukan.", show_alert=True)
            return
        existing = await session.scalar(select(BoardNotificationRoute).where(
            BoardNotificationRoute.board_id == board_id,
            BoardNotificationRoute.target_type == "destination",
            BoardNotificationRoute.destination_id == dest_id,
        ))
        if existing is not None:
            await session.delete(existing)
            msg = f"{dest.chat_title} dilepas dari board ini."
        else:
            session.add(BoardNotificationRoute(
                board_id=board_id, target_type="destination", destination_id=dest_id
            ))
            msg = f"{dest.chat_title} dipilih untuk board ini."
        await session.commit()
    text, markup = await _build_board_route_view(callback.from_user.id, board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer(msg)


@router.callback_query(F.data.startswith("bdest:reset:"))
async def cb_bdest_reset(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Gunakan di chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("Pilihan tidak valid.", show_alert=True)
        return
    board_id = int(raw_id)
    factory = get_session_factory()
    async with factory() as session:
        board = await session.get(RequestBoard, board_id)
        if board is None or board.owner_id != callback.from_user.id:
            await callback.answer("Board tidak ditemukan.", show_alert=True)
            return
        routes = list((await session.scalars(
            select(BoardNotificationRoute).where(BoardNotificationRoute.board_id == board_id)
        )).all())
        for r in routes:
            await session.delete(r)
        await session.commit()
    text, markup = await _build_board_route_view(callback.from_user.id, board_id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Kembali ke default Board Monitor.")
