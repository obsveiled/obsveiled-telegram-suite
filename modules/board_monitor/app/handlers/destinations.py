"""VIP notification destination management for groups and channels."""
from __future__ import annotations

import html

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import select

from app.database import NotificationDestination, get_session_factory
from app.plan_service import get_effective_plan, get_plan

router = Router(name="notification_destinations")


@router.message(Command("destination_add"))
async def add_destination(message: Message) -> None:
    user = message.from_user
    parts = (message.text or "").split(maxsplit=1)
    if user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan tujuan notifikasi hanya dapat dikelola melalui chat pribadi bot.")
        return
    if len(parts) != 2:
        await message.answer(
            "Format: <code>/destination_add @username_atau_chat_id</code>\n"
            "Bot harus sudah ditambahkan ke grup/channel dan memiliki izin mengirim pesan.",
            parse_mode="HTML",
        )
        return
    target = parts[1].strip()
    try:
        chat_ref = int(target) if target.lstrip("-").isdigit() else (
            target if target.startswith("@") else f"@{target}"
        )
        chat = await message.bot.get_chat(chat_ref)
        chat_type = chat.type.value if hasattr(chat.type, "value") else str(chat.type)
        if chat_type in {"group", "supergroup"}:
            destination_type = "group"
        elif chat_type == "channel":
            destination_type = "channel"
        else:
            await message.answer("Tujuan harus berupa grup atau channel Telegram.")
            return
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
            await message.answer("Bot belum memiliki izin mengirim pesan ke tujuan tersebut.")
            return
    except Exception:
        await message.answer(
            "Tujuan tidak dapat diakses. Pastikan username/chat ID benar dan bot sudah ditambahkan."
        )
        return

    factory = get_session_factory()
    async with factory() as session:
        plan_name = await get_effective_plan(session, user.id)
        plan = await get_plan(session, plan_name)
        permitted = plan.allow_groups if destination_type == "group" else plan.allow_channels
        if not permitted:
            await message.answer(
                f"Paket {plan_name.upper()} belum mengizinkan notifikasi ke {destination_type}."
            )
            return
        destination = await session.scalar(select(NotificationDestination).where(
            NotificationDestination.owner_id == user.id,
            NotificationDestination.chat_id == chat.id,
        ))
        if destination is None:
            destination = NotificationDestination(
                owner_id=user.id,
                chat_id=chat.id,
                chat_title=chat.title or str(chat.id),
                destination_type=destination_type,
                is_active=True,
            )
            session.add(destination)
        else:
            destination.chat_title = chat.title or str(chat.id)
            destination.destination_type = destination_type
            destination.is_active = True
        await session.commit()
        await session.refresh(destination)

    await message.answer(
        "✅ <b>Tujuan notifikasi ditambahkan!</b>\n"
        f"ID: <code>{destination.id}</code>\n"
        f"Nama: <b>{html.escape(destination.chat_title)}</b>\n"
        f"Tipe: {destination_type}",
        parse_mode="HTML",
    )


@router.message(Command("my_destinations"))
async def list_destinations(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Pengaturan tujuan notifikasi hanya dapat dikelola melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        plan_name = await get_effective_plan(session, message.from_user.id)
        plan = await get_plan(session, plan_name)
        items = list((await session.scalars(
            select(NotificationDestination).where(
                NotificationDestination.owner_id == message.from_user.id
            ).order_by(NotificationDestination.id)
        )).all())
    if not items:
        await message.answer("Belum ada tujuan grup/channel. Tambahkan dengan /destination_add.")
        return
    lines = []
    for item in items:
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
        lines.append(
            f"• <code>{item.id}</code> — <b>{html.escape(item.chat_title)}</b> "
            f"({item.destination_type}) · {status}"
        )
    await message.answer("<b>Tujuan notifikasi</b>\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("destination_remove"))
async def remove_destination(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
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
        item.is_active = False
        await session.commit()
    await message.answer("Tujuan notifikasi dinonaktifkan.")
