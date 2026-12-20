"""Owner-only operational overview and per-user inspection."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, or_, select

from app.config import get_settings
from app.database import (
    KeywordRule,
    KeywordSource,
    MonitoringIdentity,
    RequestBoard,
    TelegramUser,
    VIPSubscription,
    WorkerHeartbeat,
    get_session_factory,
)
from app.handlers.ui import render_callback
from app.plan_service import get_effective_plan

router = Router(name="owner_dashboard")


def _is_owner(user_id: int | None) -> bool:
    return user_id is not None and user_id in get_settings().owner_ids


@router.message(Command("owner_dashboard"))
async def owner_dashboard(message: Message) -> None:
    if not _is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
        return
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    async with factory() as session:
        users = list((await session.scalars(select(TelegramUser))).all())
        active_users = await session.scalar(select(func.count()).select_from(TelegramUser).where(
            TelegramUser.last_seen_at >= now - timedelta(days=30)
        ))
        vip_count = 0
        for user in users:
            if await get_effective_plan(session, user.telegram_id) == "vip":
                vip_count += 1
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
    basic_count = len(users) - vip_count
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
    await message.answer(
        "<b>📊 Owner Dashboard</b>\n\n"
        f"👥 Total pengguna: <b>{len(users)}</b>\n"
        f"🟢 Aktif 30 hari terakhir: <b>{active_users}</b>\n"
        f"• Basic: {basic_count}\n• VIP efektif: {vip_count}\n"
        f"💎 Data VIP aktif: <b>{active_vips}</b>\n\n"
        f"📌 Request Board aktif: <b>{active_boards}</b>/{total_boards}\n"
        f"📡 Base channel aktif: <b>{active_sources}</b>\n"
        f"🔑 Keyword tersimpan: <b>{total_keywords}</b>\n"
        f"⚙️ MTProto worker: <b>{worker_status}</b>\n"
        f"Heartbeat terakhir: {worker_seen}\n\n"
        "<b>Monitoring identities</b>\n" + "\n".join(identity_lines) +
        "\n\nGunakan /owner_user ID_TELEGRAM untuk detail pengguna.",
        parse_mode="HTML", reply_markup=_identity_keyboard(identities),
    )


@router.message(Command("owner_user"))
async def owner_user_detail(message: Message) -> None:
    if not _is_owner(message.from_user.id if message.from_user else None):
        return
    if message.chat.type != "private":
        await message.answer("Perintah Owner hanya dapat digunakan melalui chat pribadi.")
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
        plan = await get_effective_plan(session, user_id)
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
        f"Plan efektif: <b>{plan.upper()}</b>\n"
        f"VIP berakhir: {vip_status}\n"
        f"Pertama menggunakan bot: {user.first_seen_at}\n"
        f"Aktivitas terakhir: {user.last_seen_at}\n\n"
        "<b>Request Boards</b>\n" + "\n".join(board_lines) +
        "\n\n<b>Keyword sources</b>\n" + "\n".join(source_lines) +
        "\n\n<b>Keywords</b>\n" + "\n".join(keyword_lines),
        parse_mode="HTML",
    )

def _identity_keyboard(identities: list[MonitoringIdentity]) -> InlineKeyboardMarkup | None:
    rows = []
    for item in identities:
        toggle_label = f"⏸ Putuskan #{item.id}" if item.is_active else f"▶️ Aktifkan #{item.id}"
        type_label = f"👤 User #{item.id}" if item.identity_type == "system" else f"⚙️ Worker #{item.id}"
        rows.append([
            InlineKeyboardButton(text=toggle_label, callback_data=f"owner:identity:toggle:{item.id}"),
            InlineKeyboardButton(text=type_label, callback_data=f"owner:identity:type:{item.id}"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


@router.callback_query(F.data.startswith("owner:identity:"))
async def owner_identity_action(callback: CallbackQuery) -> None:
    if not _is_owner(callback.from_user.id if callback.from_user else None):
        await callback.answer("Khusus Owner.", show_alert=True)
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
    await _render_dashboard_callback(callback)
    await callback.answer("Pengaturan identity diperbarui.")

async def _render_dashboard_callback(callback: CallbackQuery) -> None:
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    async with factory() as session:
        users = list((await session.scalars(select(TelegramUser))).all())
        active_users = await session.scalar(select(func.count()).select_from(TelegramUser).where(
            TelegramUser.last_seen_at >= now - timedelta(days=30)
        ))
        vip_count = 0
        for user in users:
            if await get_effective_plan(session, user.telegram_id) == "vip":
                vip_count += 1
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
    basic_count = len(users) - vip_count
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
    await render_callback(
        callback,
        "<b>📊 Owner Dashboard</b>\n\n"
        f"👥 Total pengguna: <b>{len(users)}</b>\n"
        f"🟢 Aktif 30 hari terakhir: <b>{active_users}</b>\n"
        f"• Basic: {basic_count}\n• VIP efektif: {vip_count}\n"
        f"💎 Data VIP aktif: <b>{active_vips}</b>\n\n"
        f"📌 Request Board aktif: <b>{active_boards}</b>/{total_boards}\n"
        f"📡 Base channel aktif: <b>{active_sources}</b>\n"
        f"🔑 Keyword tersimpan: <b>{total_keywords}</b>\n"
        f"⚙ MTProto worker: <b>{worker_status}</b>\n"
        f"Heartbeat terakhir: {worker_seen}\n\n"
        "<b>Monitoring identities</b>\n" + "\n".join(identity_lines) +
        "\n\nGunakan /owner_user ID_TELEGRAM untuk detail pengguna.",
        reply_markup=_identity_keyboard(identities),
        parse_mode="HTML",
    )
