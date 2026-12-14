"""Read and leave regular-member Telegram groups/channels using an owner's session."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

from app.config import get_settings
from app.database import MonitoringIdentity, get_session_factory
from app.session_vault import load_monitoring_session


@dataclass(frozen=True, slots=True)
class MemberDialog:
    peer_id: int
    title: str
    kind: str
    username: str | None = None


def classify_member_dialog(dialog) -> str | None:
    """Return 'groups'/'channels' only for dialogs where the account is a regular member."""
    entity = getattr(dialog, "entity", None)
    if isinstance(entity, Channel):
        if getattr(entity, "left", False) or getattr(entity, "creator", False):
            return None
        if getattr(entity, "admin_rights", None) is not None:
            return None
        if getattr(entity, "broadcast", False):
            return "channels"
        if getattr(entity, "megagroup", False):
            return "groups"
        return None
    if isinstance(entity, Chat):
        if (
            getattr(entity, "left", False)
            or getattr(entity, "kicked", False)
            or getattr(entity, "creator", False)
            or getattr(entity, "admin_rights", None) is not None
        ):
            return None
        return "groups"
    return None


def _to_member_dialog(dialog) -> MemberDialog | None:
    kind = classify_member_dialog(dialog)
    if kind is None:
        return None
    entity = dialog.entity
    return MemberDialog(
        peer_id=utils.get_peer_id(entity),
        title=(dialog.title or getattr(entity, "title", "") or "Tanpa nama")[:256],
        kind=kind,
        username=getattr(entity, "username", None),
    )


async def _open_owner_client(owner_id: int) -> TelegramClient:
    settings = get_settings()
    if not settings.api_id or not settings.api_hash:
        raise RuntimeError("API_ID/API_HASH belum dikonfigurasi pada runtime.")
    factory = get_session_factory()
    async with factory() as session:
        identity = await session.scalar(select(MonitoringIdentity).where(
            MonitoringIdentity.owner_id == owner_id,
            MonitoringIdentity.identity_type == "user",
            MonitoringIdentity.label == f"user:{owner_id}:personal",
            MonitoringIdentity.is_active.is_(True),
        ))
        if identity is None:
            raise LookupError("Akun Telegram pribadi belum terhubung atau sedang dinonaktifkan.")
        session_string = await load_monitoring_session(
            session, identity.id, requesting_owner_id=owner_id
        )

    client = TelegramClient(StringSession(session_string), settings.api_id, settings.api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise LookupError("Sesi Telegram sudah tidak terotorisasi. Hubungkan ulang akunmu.")
        return client
    except Exception:
        await client.disconnect()
        raise


async def list_member_dialogs(owner_id: int, kind: str) -> list[MemberDialog]:
    """Return all regular-member dialogs of the requested kind; admins/owners are excluded."""
    if kind not in {"groups", "channels"}:
        raise ValueError("Jenis daftar tidak valid.")
    client = await _open_owner_client(owner_id)
    try:
        results: list[MemberDialog] = []
        async for dialog in client.iter_dialogs():
            item = _to_member_dialog(dialog)
            if item is not None and item.kind == kind:
                results.append(item)
        results.sort(key=lambda item: item.title.casefold())
        return results
    finally:
        await client.disconnect()


async def find_member_dialog(owner_id: int, peer_id: int) -> MemberDialog | None:
    """Find one target and verify that it is still a regular-member dialog."""
    client = await _open_owner_client(owner_id)
    try:
        async for dialog in client.iter_dialogs():
            if utils.get_peer_id(dialog.entity) != peer_id:
                continue
            return _to_member_dialog(dialog)
        return None
    finally:
        await client.disconnect()


async def leave_member_dialog(owner_id: int, peer_id: int) -> str:
    """Leave one freshly revalidated regular-member dialog belonging to the owner."""
    client = await _open_owner_client(owner_id)
    try:
        async for dialog in client.iter_dialogs():
            if utils.get_peer_id(dialog.entity) != peer_id:
                continue
            item = _to_member_dialog(dialog)
            if item is None:
                raise PermissionError(
                    "Hanya grup/channel dengan status member biasa yang bisa dikelola di sini."
                )
            await client.delete_dialog(dialog.entity)
            return item.title
        raise LookupError("Grup/channel tidak ditemukan di daftar terbaru. Muat ulang daftar.")
    finally:
        await client.disconnect()
