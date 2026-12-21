"""Owner & Admin operational dashboard, panel navigation, and per-user inspection."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from app.access_service import (
    RANK_ADMIN,
    RANK_BASIC,
    RANK_OWNER,
    RANK_VIP,
    count_users_by_rank,
    get_user_rank,
    is_owner,
    is_staff,
    rank_badge,
)
from app.database import (
    BotGroup,
    KeywordRule,
    KeywordSource,
    MonitoringIdentity,
    RequestBoard,
    TelegramUser,
    VIPSubscription,
    WorkerHeartbeat,
    get_session_factory,
)
from app.handlers.ui import render_callback, styled_button

router = Router(name="owner_dashboard")


async def _ensure_staff(user_id: int | None) -> bool:
    if user_id is None:
        return False
    factory = get_session_factory()
    async with factory() as session:
        return await is_staff(session, user_id)


def _panel_keyboard(identities: list[MonitoringIdentity], viewer_is_owner: bool) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📢 Broadcast", callback_data="bc:open"),
            InlineKeyboardButton(text="🔒 Force Join", callback_data="fj:open"),
        ],
        [
            InlineKeyboardButton(text="⚙️ Paket & Limit", callback_data="plan:back"),
            InlineKeyboardButton(text="📝 Edit Wording", callback_data="tpl:open"),
        ],
    ]
    if viewer_is_owner:
        rows[1].append(InlineKeyboardButton(text="👑 Kelola Rank", callback_data="ranks:open"))
        rows.append([
            styled_button("📊 Master Excel", callback_data="owner:master_xlsx", style="primary"),
            styled_button("🩺 Status Bot", callback_data="owner:status", style="success"),
        ])
    for item in identities:
        toggle_label = f"⏸ Putuskan #{item.id}" if item.is_active else f"▶️ Aktifkan #{item.id}"
        type_label = f"👤 User #{item.id}" if item.identity_type == "system" else f"⚙️ Worker #{item.id}"
        rows.append([
            InlineKeyboardButton(text=toggle_label, callback_data=f"owner:identity:toggle:{item.id}"),
            InlineKeyboardButton(text=type_label, callback_data=f"owner:identity:type:{item.id}"),
        ])
    rows.append([InlineKeyboardButton(text="↩ Menu Utama", callback_data="suite:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _build_dashboard_payload(viewer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    async with factory() as session:
        users = list((await session.scalars(select(TelegramUser))).all())
        active_users = await session.scalar(select(func.count()).select_from(TelegramUser).where(
            TelegramUser.last_seen_at >= now - timedelta(days=30)
        ))
        counts = await count_users_by_rank(session)
        active_boards = await session.scalar(select(func.count()).select_from(RequestBoard).where(
            RequestBoard.is_active.is_(True)
        ))
        total_boards = await session.scalar(select(func.count()).select_from(RequestBoard))
        active_sources = await session.scalar(select(func.count()).select_from(KeywordSource).where(
            KeywordSource.is_active.is_(True)
        ))
        total_keywords = await session.scalar(select(func.count()).select_from(KeywordRule))
        active_vips = await session.scalar(select(func.count()).select_from(VIPSubscription).where(
            or_(VIPSubscription.expires_at.is_(None), VIPSubscription.expires_at > now)
        ))
        identities = list((await session.scalars(select(MonitoringIdentity))).all())
        heartbeat = await session.get(WorkerHeartbeat, "mtproto")

    if heartbeat is None:
        worker_status = "Belum pernah terhubung"
        worker_seen = "—"
    else:
        last_seen = heartbeat.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        online = heartbeat.status == "online" and now - last_seen < timedelta(seconds=90)
        worker_status = "🟢 Online" if online else "🔴 Offline"
        worker_seen = last_seen.strftime("%d-%m-%Y %H:%M:%S UTC")

    identity_lines = [
        f"• {html.escape(item.label)} ({item.identity_type}) — {'aktif' if item.is_active else 'nonaktif'}"
        for item in identities
    ] or ["• Belum ada monitoring identity."]

    viewer_is_owner = is_owner(viewer_id)
    title = "📊 Owner Panel" if viewer_is_owner else "🛡 Admin Panel"
    text = (
        f"<b>{title}</b>\n\n"
        f"👥 Total pengguna: <b>{len(users)}</b>\n"
        f"🟢 Aktif 30 hari terakhir: <b>{active_users}</b>\n"
        f"• 👑 Owner: {counts[RANK_OWNER]}\n"
        f"• 🛡 Admin: {counts[RANK_ADMIN]}\n"
        f"• 💎 VIP: {counts[RANK_VIP]}\n"
        f"• 👤 Basic: {counts[RANK_BASIC]}\n"
        f"💎 Data VIP aktif: <b>{active_vips}</b>\n\n"
        f"📌 Request Board aktif: <b>{active_boards}</b>/{total_boards}\n"
        f"📡 Base channel aktif: <b>{active_sources}</b>\n"
        f"🔑 Keyword tersimpan: <b>{total_keywords}</b>\n"
        f"⚙️ MTProto worker: <b>{worker_status}</b>\n"
        f"Heartbeat terakhir: {worker_seen}\n\n"
        "<b>Monitoring identities</b>\n" + "\n".join(identity_lines) +
        "\n\nGunakan <code>/owner_user ID_TELEGRAM</code> untuk detail pengguna."
    )
    return text, _panel_keyboard(identities, viewer_is_owner)


@router.message(Command("owner_dashboard", "owner"))
async def owner_dashboard(message: Message) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah panel hanya dapat digunakan melalui chat pribadi.")
        return
    text, markup = await _build_dashboard_payload(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data == "owner:status")
async def owner_status_callback(callback: CallbackQuery) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    import os
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    async with factory() as session:
        total_users = await session.scalar(select(func.count()).select_from(TelegramUser)) or 0
        total_groups = await session.scalar(select(func.count()).select_from(BotGroup).where(BotGroup.is_active.is_(True))) or 0
        active_boards = await session.scalar(select(func.count()).select_from(RequestBoard).where(RequestBoard.is_active.is_(True))) or 0
        active_sources = await session.scalar(select(func.count()).select_from(KeywordSource).where(KeywordSource.is_active.is_(True))) or 0
        active_keywords = await session.scalar(select(func.count()).select_from(KeywordRule).where(KeywordRule.is_active.is_(True))) or 0
        heartbeat = await session.get(WorkerHeartbeat, "mtproto")
    if heartbeat is None:
        wk = "Belum pernah terhubung"
    else:
        seen = heartbeat.last_seen_at
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
        online = heartbeat.status == "online" and now - seen < timedelta(seconds=90)
        wk = f"{'🟢 Online' if online else '🔴 Offline'} ({seen.strftime('%d-%m %H:%M UTC')})"
    sheet_id = (os.getenv("MASTER_GSHEET_ID") or "").strip()
    sa_val = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if sheet_id and sa_val:
        if sa_val.startswith("{"):
            gs_status = "🟢 Aktif (inline JSON)"
        elif os.path.isfile(sa_val):
            gs_status = f"🟢 Aktif ({os.path.basename(sa_val)})"
        else:
            gs_status = f"⚠️ File key tidak ditemukan: {html.escape(sa_val)}"
    elif sheet_id or sa_val:
        gs_status = "🟡 Belum lengkap (cek MASTER_GSHEET_ID & GOOGLE_SERVICE_ACCOUNT_JSON)"
    else:
        gs_status = "⚪ Nonaktif (env belum diisi)"
    text = (
        "<b>🩺 Status Bot</b>\n\n"
        f"• Pengguna terdaftar: <b>{total_users}</b>\n"
        f"• Grup tercatat (Broadcast): <b>{total_groups}</b>\n"
        f"• Request Board aktif: <b>{active_boards}</b>\n"
        f"• Sumber WTB aktif: <b>{active_sources}</b>\n"
        f"• Keyword/Banned aktif: <b>{active_keywords}</b>\n"
        f"• MTProto Worker: <b>{wk}</b>\n"
        f"• Google Sheets Sync: <b>{gs_status}</b>"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [styled_button("🔄 Muat Ulang", callback_data="owner:status", style="primary")],
        [styled_button("↩ Panel Owner", callback_data="owner:panel")],
    ])
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "owner:panel")
async def owner_panel_callback(callback: CallbackQuery) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi.", show_alert=True)
        return
    text, markup = await _build_dashboard_payload(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.message(Command("owner_user"))
async def owner_user_detail(message: Message) -> None:
    if not await _ensure_staff(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah panel hanya dapat digunakan melalui chat pribadi.")
        return
    parts = (message.text or "").split()
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Format: <code>/owner_user ID_TELEGRAM</code>", parse_mode="HTML")
        return
    user_id = int(parts[1])
    factory = get_session_factory()
    async with factory() as session:
        user = await session.get(TelegramUser, user_id)
        if user is None:
            await message.answer("Pengguna belum pernah menggunakan bot.")
            return
        rank = await get_user_rank(session, user_id)
        boards = list((await session.scalars(select(RequestBoard).where(
            RequestBoard.owner_id == user_id
        ).order_by(RequestBoard.id))).all())
        sources = list((await session.scalars(select(KeywordSource).where(
            KeywordSource.owner_id == user_id
        ).order_by(KeywordSource.id))).all())
        keywords = list((await session.scalars(select(KeywordRule).where(
            KeywordRule.owner_id == user_id
        ).order_by(KeywordRule.id))).all())
        vip = await session.get(VIPSubscription, user_id)
    username = f"@{html.escape(user.username)}" if user.username else "—"
    board_lines = [
        f"• #{item.id} {html.escape(item.source_name)} — {'aktif' if item.is_active else 'nonaktif'}"
        for item in boards
    ] or ["• Tidak ada"]
    source_lines = [
        f"• #{item.id} {html.escape(item.chat_title)} — {'aktif' if item.is_active else 'nonaktif'}"
        for item in sources
    ] or ["• Tidak ada"]
    keyword_lines = [
        f"• #{item.id} {html.escape(item.keyword)} — {'aktif' if item.is_active else 'nonaktif'}"
        for item in keywords
    ] or ["• Tidak ada"]
    vip_status = "Tidak ada" if vip is None else (
        "Permanen" if vip.expires_at is None
        else vip.expires_at.strftime("%d-%m-%Y %H:%M UTC")
    )
    await message.answer(
        "<b>👤 Detail Pengguna</b>\n"
        f"ID: <code>{user.telegram_id}</code>\n"
        f"Nama: {html.escape(user.first_name)} {html.escape(user.last_name)}\n"
        f"Username: {username}\n"
        f"Rank: <b>{rank_badge(rank)}</b>\n"
        f"VIP berakhir: {vip_status}\n"
        f"Pertama menggunakan bot: {user.first_seen_at}\n"
        f"Aktivitas terakhir: {user.last_seen_at}\n\n"
        "<b>Request Boards</b>\n" + "\n".join(board_lines) +
        "\n\n<b>Keyword sources</b>\n" + "\n".join(source_lines) +
        "\n\n<b>Keywords</b>\n" + "\n".join(keyword_lines),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("owner:identity:"))
async def owner_identity_action(callback: CallbackQuery) -> None:
    if not await _ensure_staff(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner/Admin.", show_alert=True)
        return
    parts = (callback.data or "").split(":")
    if len(parts) != 4 or parts[2] not in {"toggle", "type"} or not parts[3].isdigit():
        await callback.answer("Permintaan tidak valid.", show_alert=True)
        return
    action, identity_id = parts[2], int(parts[3])
    factory = get_session_factory()
    async with factory() as session:
        record = await session.get(MonitoringIdentity, identity_id)
        if record is None:
            await callback.answer("Identity tidak ditemukan.", show_alert=True)
            return
        if action == "toggle":
            record.is_active = not record.is_active
        else:
            record.identity_type = "user" if record.identity_type == "system" else "system"
        await session.commit()
    text, markup = await _build_dashboard_payload(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Pengaturan identity diperbarui.")
