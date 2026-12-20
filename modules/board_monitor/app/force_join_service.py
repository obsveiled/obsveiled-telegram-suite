"""Force Join / Force Sub database helpers and Telegram membership verification."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import ForceJoinChannel

logger = logging.getLogger("board_monitor.force_join")

_TME_LINK_RE = re.compile(r"^(?:https?://)?t\.me/([A-Za-z0-9_]{4,64})/?$", re.IGNORECASE)
_USERNAME_RE = re.compile(r"^@([A-Za-z0-9_]{4,64})$")
_ID_RE = re.compile(r"^-100\d+$")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def normalize_chat_ref(raw: str) -> str:
    """Normalize @username, t.me/username, or -100... chat id."""
    cleaned = raw.strip()
    if _ID_RE.match(cleaned):
        return cleaned
    m = _USERNAME_RE.match(cleaned)
    if m:
        return f"@{m.group(1)}"
    m = _TME_LINK_RE.match(cleaned)
    if m:
        return f"@{m.group(1)}"
    raise ValueError(
        "Format channel/grup tidak valid. Gunakan @username, https://t.me/username, atau ID -100..."
    )


def default_invite_url(chat_ref: str) -> str:
    if chat_ref.startswith("@"):
        return f"https://t.me/{chat_ref[1:]}"
    return ""


def is_rule_active_now(rule: ForceJoinChannel, now: datetime | None = None) -> bool:
    if not rule.is_active:
        return False
    if rule.expires_at is None:
        return True
    current = now or datetime.now(timezone.utc)
    return _utc(rule.expires_at) > current


def is_member_status_allowed(status: str | None, is_member: bool | None = None) -> bool:
    if not status:
        return False
    lowered = str(status).lower()
    if lowered in {"creator", "administrator", "member"}:
        return True
    if lowered == "restricted":
        return bool(is_member)
    return False


async def add_force_join_channel(
    session: AsyncSession,
    chat_ref: str,
    added_by: int,
    days: int | None = None,
    chat_id: int | None = None,
    title: str = "",
    invite_url: str = "",
) -> ForceJoinChannel:
    if days is not None and (days < 1 or days > 36500):
        raise ValueError("Durasi Force Join harus antara 1 dan 36.500 hari.")
    normalized = normalize_chat_ref(chat_ref)
    if chat_id is None and _ID_RE.match(normalized):
        chat_id = int(normalized)
    url = invite_url.strip() or default_invite_url(normalized)
    expires_at = None if days is None else datetime.now(timezone.utc) + timedelta(days=days)
    row = ForceJoinChannel(
        chat_ref=normalized,
        chat_id=chat_id,
        title=title.strip() or normalized,
        invite_url=url,
        expires_at=expires_at,
        is_active=True,
        added_by=added_by,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def list_all_force_join_channels(session: AsyncSession) -> list[ForceJoinChannel]:
    return list((await session.scalars(
        select(ForceJoinChannel).order_by(ForceJoinChannel.id)
    )).all())


async def list_active_force_join_channels(session: AsyncSession) -> list[ForceJoinChannel]:
    now = datetime.now(timezone.utc)
    rows = await list_all_force_join_channels(session)
    return [row for row in rows if is_rule_active_now(row, now)]


async def toggle_force_join_channel(session: AsyncSession, rule_id: int) -> ForceJoinChannel | None:
    row = await session.get(ForceJoinChannel, rule_id)
    if row is None:
        return None
    row.is_active = not row.is_active
    await session.commit()
    await session.refresh(row)
    return row


async def delete_force_join_channel(session: AsyncSession, rule_id: int) -> bool:
    row = await session.get(ForceJoinChannel, rule_id)
    if row is None:
        return False
    await session.delete(row)
    await session.commit()
    return True


async def get_missing_force_join_channels(
    bot, session: AsyncSession, user_id: int
) -> list[ForceJoinChannel]:
    """Return active Force Join channels/groups that user_id has not joined yet."""
    active_rules = await list_active_force_join_channels(session)
    if not active_rules:
        return []
    missing: list[ForceJoinChannel] = []
    for rule in active_rules:
        target = rule.chat_id if rule.chat_id is not None else rule.chat_ref
        try:
            member = await bot.get_chat_member(chat_id=target, user_id=user_id)
        except Exception as exc:
            logger.warning(
                "Force Join check skipped for rule_id=%s (%s): %s",
                rule.id, rule.chat_ref, type(exc).__name__,
            )
            continue
        status = getattr(member, "status", None)
        status_val = getattr(status, "value", status)
        is_mem = getattr(member, "is_member", None)
        if not is_member_status_allowed(status_val, is_mem):
            missing.append(rule)
    return missing
