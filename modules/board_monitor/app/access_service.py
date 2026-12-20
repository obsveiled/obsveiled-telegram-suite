"""Rank hierarchy and role helpers: Owner > Admin > VIP > Basic."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import TelegramUser, UserRole, VIPSubscription

RANK_OWNER = "owner"
RANK_ADMIN = "admin"
RANK_VIP = "vip"
RANK_BASIC = "basic"

RANK_ORDER = (RANK_OWNER, RANK_ADMIN, RANK_VIP, RANK_BASIC)

RANK_BADGES = {
    RANK_OWNER: "👑 Owner",
    RANK_ADMIN: "🛡 Admin",
    RANK_VIP: "💎 VIP",
    RANK_BASIC: "👤 Basic",
}

RANK_LABELS = {
    "all": "Semua Pengguna",
    RANK_OWNER: "Owner",
    RANK_ADMIN: "Admin",
    RANK_VIP: "VIP",
    RANK_BASIC: "Basic",
}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def is_owner(user_id: int | None) -> bool:
    """Return True if user_id is configured in OWNER_TELEGRAM_IDS."""
    return user_id is not None and user_id in get_settings().owner_ids


def rank_badge(rank: str) -> str:
    return RANK_BADGES.get(rank, RANK_BADGES[RANK_BASIC])


async def is_admin(session: AsyncSession, user_id: int | None) -> bool:
    if user_id is None:
        return False
    record = await session.get(UserRole, user_id)
    return record is not None and record.role == RANK_ADMIN


async def is_staff(session: AsyncSession, user_id: int | None) -> bool:
    """Owner or Admin may open the management panel (only Owner may change ranks)."""
    if is_owner(user_id):
        return True
    return await is_admin(session, user_id)


async def get_user_rank(session: AsyncSession, user_id: int | None) -> str:
    """Resolve effective rank with strict precedence: owner > admin > vip > basic."""
    if is_owner(user_id):
        return RANK_OWNER
    if user_id is None:
        return RANK_BASIC
    if await is_admin(session, user_id):
        return RANK_ADMIN
    subscription = await session.get(VIPSubscription, user_id)
    if subscription is not None:
        if subscription.expires_at is None or _utc(subscription.expires_at) > datetime.now(timezone.utc):
            return RANK_VIP
    return RANK_BASIC


async def grant_admin(session: AsyncSession, user_id: int, granted_by: int) -> UserRole:
    """Promote a user to Admin. Caller must enforce Owner-only access."""
    if is_owner(user_id):
        raise ValueError("Pengguna tersebut sudah merupakan Owner.")
    now = datetime.now(timezone.utc)
    record = await session.get(UserRole, user_id)
    if record is None:
        record = UserRole(
            user_id=user_id,
            role=RANK_ADMIN,
            granted_by=granted_by,
            created_at=now,
            updated_at=now,
        )
        session.add(record)
    else:
        record.role = RANK_ADMIN
        record.granted_by = granted_by
        record.updated_at = now
    await session.commit()
    await session.refresh(record)
    return record


async def revoke_admin(session: AsyncSession, user_id: int) -> bool:
    """Demote an Admin back to VIP/Basic. Caller must enforce Owner-only access."""
    record = await session.get(UserRole, user_id)
    if record is None or record.role != RANK_ADMIN:
        return False
    await session.delete(record)
    await session.commit()
    return True


async def list_admins(session: AsyncSession) -> list[UserRole]:
    return list((await session.scalars(
        select(UserRole).where(UserRole.role == RANK_ADMIN).order_by(UserRole.user_id)
    )).all())


async def count_users_by_rank(session: AsyncSession) -> dict[str, int]:
    """Return counts of known users grouped by their effective rank."""
    users = list((await session.scalars(select(TelegramUser))).all())
    counts = {RANK_OWNER: 0, RANK_ADMIN: 0, RANK_VIP: 0, RANK_BASIC: 0}
    for user in users:
        rank = await get_user_rank(session, user.telegram_id)
        counts[rank] = counts.get(rank, 0) + 1
    return counts


async def list_user_ids_by_rank(session: AsyncSession, target_rank: str) -> list[int]:
    """Return deduplicated Telegram user IDs matching 'all' or a specific rank."""
    target = target_rank.lower().strip()
    if target not in {"all", *RANK_ORDER}:
        raise ValueError(f"Target rank tidak valid: {target_rank}")
    users = list((await session.scalars(select(TelegramUser.telegram_id))).all())
    if target == "all":
        return sorted(set(users))
    matched: list[int] = []
    for uid in sorted(set(users)):
        if await get_user_rank(session, uid) == target:
            matched.append(uid)
    return matched
