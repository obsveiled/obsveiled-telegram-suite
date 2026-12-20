"""Read and leave Telegram groups/channels using an owner's session."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from telethon import TelegramClient, utils
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

from app.config import get_settings
from app.database import MonitoringIdentity, get_session_factory
from app.session_vault import load_monitoring_session

VALID_KINDS = {"groups", "channels"}
VALID_ROLES = {"all", "member", "admin"}


@dataclass(frozen=True, slots=True)
class MemberDialog:
    peer_id: int
    title: str
    kind: str
    username: str | None = None
    role: str = "member"


def classify_dialog_role(dialog) -> tuple[str, str] | None:
    """Return (kind, role) for active groups/channels, or None for private/left chats.

    role is one of 'member', 'admin', or 'owner'.
    """
    entity = getattr(dialog, "entity", None)
    if isinstance(entity, Channel):
        if getattr(entity, "left", False):
            return None
        if getattr(entity, "broadcast", False):
            kind = "channels"
        elif getattr(entity, "megagroup", False):
            kind = "groups"
        else:
            return None
        if getattr(entity, "creator", False):
            role = "owner"
        elif getattr(entity, "admin_rights", None) is not None:
            role = "admin"
        else:
            role = "member"
        return kind, role
    if isinstance(entity, Chat):
        if getattr(entity, "left", False) or getattr(entity, "kicked", False):
            return None
        if getattr(entity, "creator", False):
            role = "owner"
        elif getattr(entity, "admin_rights", None) is not None:
            role = "admin"
        else:
            role = "member"
        return "groups", role
    return None


def classify_member_dialog(dialog) -> str | None:
    """Return 'groups'/'channels' only for dialogs where the account is a regular member."""
    classified = classify_dialog_role(dialog)
    if classified is None:
        return None
    kind, role = classified
    return kind if role == "member" else None


def _to_dialog(dialog) -> MemberDialog | None:
    classified = classify_dialog_role(dialog)
    if classified is None:
        return None
    kind, role = classified
    entity = dialog.entity
    return MemberDialog(
        peer_id=utils.get_peer_id(entity),
        title=(dialog.title or getattr(entity, "title", "") or "Tanpa nama")[:256],
        kind=kind,
        username=getattr(entity, "username", None),
        role=role,
    )


def _to_member_dialog(dialog) -> MemberDialog | None:
    item = _to_dialog(dialog)
    if item is None or item.role != "member":
        return None
    return item


def _matches_role_filter(role: str, role_filter: str) -> bool:
    if role_filter == "all":
        return True
    if role_filter == "member":
        return role == "member"
    if role_filter == "admin":
        return role in {"admin", "owner"}
    return False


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


async def list_dialogs(owner_id: int, kind: str, role_filter: str = "member") -> list[MemberDialog]:
    """Return groups or channels matching role_filter ('all', 'member', or 'admin')."""
    if kind not in VALID_KINDS:
        raise ValueError("Jenis daftar tidak valid.")
    if role_filter not in VALID_ROLES:
        raise ValueError("Filter peran tidak valid.")
    client = await _open_owner_client(owner_id)
    try:
        results: list[MemberDialog] = []
        async for dialog in client.iter_dialogs():
            item = _to_dialog(dialog)
            if item is not None and item.kind == kind and _matches_role_filter(item.role, role_filter):
                results.append(item)
        results.sort(key=lambda item: item.title.casefold())
        return results
    finally:
        await client.disconnect()


async def list_member_dialogs(owner_id: int, kind: str) -> list[MemberDialog]:
    """Return all regular-member dialogs of the requested kind; admins/owners are excluded."""
    return await list_dialogs(owner_id, kind, role_filter="member")


async def find_dialog(owner_id: int, peer_id: int) -> MemberDialog | None:
    """Find one group/channel dialog regardless of role."""
    client = await _open_owner_client(owner_id)
    try:
        async for dialog in client.iter_dialogs():
            if utils.get_peer_id(dialog.entity) != peer_id:
                continue
            return _to_dialog(dialog)
        return None
    finally:
        await client.disconnect()


async def find_member_dialog(owner_id: int, peer_id: int) -> MemberDialog | None:
    """Find one target and verify that it is still a regular-member dialog."""
    item = await find_dialog(owner_id, peer_id)
    if item is None or item.role != "member":
        return None
    return item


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
                    "Hanya grup/channel dengan status member biasa yang bisa dikeluarkan di sini."
                )
            await client.delete_dialog(dialog.entity)
            return item.title
        raise LookupError("Grup/channel tidak ditemukan di daftar terbaru. Muat ulang daftar.")
    finally:
        await client.disconnect()


async def leave_all_member_dialogs(owner_id: int, kind: str) -> tuple[int, int]:
    """Leave all regular-member dialogs of the given kind.

    Admin and owner dialogs are strictly skipped. Returns (left_count, skipped_protected_count).
    """
    if kind not in VALID_KINDS:
        raise ValueError("Jenis daftar tidak valid.")
    client = await _open_owner_client(owner_id)
    left_count = 0
    skipped_protected = 0
    try:
        targets = []
        async for dialog in client.iter_dialogs():
            item = _to_dialog(dialog)
            if item is None or item.kind != kind:
                continue
            if item.role != "member":
                skipped_protected += 1
                continue
            targets.append(dialog.entity)
        for entity in targets:
            await client.delete_dialog(entity)
            left_count += 1
        return left_count, skipped_protected
    finally:
        await client.disconnect()
