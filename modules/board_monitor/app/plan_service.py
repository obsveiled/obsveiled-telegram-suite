"""Plan defaults, owner-editable entitlements, and VIP lifecycle helpers."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import PlanSetting, UserRole, VIPGrantEvent, VIPSubscription

PLAN_DEFAULTS = {
    "basic": {
        "max_boards": 3,
        "max_keyword_sources": 0,
        "max_keywords": 0,
        "allow_dm": True,
        "allow_groups": False,
        "allow_channels": False,
        "daily_digest": True,
        "keyword_alert": False,
        "request_board": True,
    },
    "vip": {
        "max_boards": 15,
        "max_keyword_sources": 0,
        "max_keywords": 0,
        "allow_dm": True,
        "allow_groups": True,
        "allow_channels": True,
        "daily_digest": True,
        "keyword_alert": False,
        "request_board": True,
    },
}
OWNER_UNLIMITED_PLAN = SimpleNamespace(
    plan_name="owner",
    max_boards=999_999,
    max_keyword_sources=999_999,
    max_keywords=999_999,
    allow_dm=True,
    allow_groups=True,
    allow_channels=True,
    daily_digest=True,
    keyword_alert=True,
    request_board=True,
)
EDITABLE_LIMITS = {"max_boards", "max_keyword_sources", "max_keywords"}
EDITABLE_FEATURES = {
    "allow_dm", "allow_groups", "allow_channels",
    "daily_digest", "keyword_alert", "request_board",
}


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def ensure_default_plans(session: AsyncSession) -> None:
    """Create missing Basic/VIP rows without overwriting Owner changes."""
    existing = set((await session.scalars(select(PlanSetting.plan_name))).all())
    for name, values in PLAN_DEFAULTS.items():
        if name not in existing:
            session.add(PlanSetting(plan_name=name, **values))
    await session.commit()


async def get_plan(session: AsyncSession, name: str) -> PlanSetting:
    if name == "owner":
        return OWNER_UNLIMITED_PLAN
    if name not in PLAN_DEFAULTS:
        raise KeyError(f"Unknown plan: {name}")
    await ensure_default_plans(session)
    plan = await session.get(PlanSetting, name)
    if plan is None:
        raise RuntimeError(f"Plan configuration missing: {name}")
    return plan


async def update_plan_value(
    session: AsyncSession, plan_name: str, field: str, value: int | bool, owner_id: int
) -> None:
    if field not in EDITABLE_LIMITS | EDITABLE_FEATURES:
        raise ValueError("Pengaturan paket tidak dikenal.")
    plan = await get_plan(session, plan_name)
    if field in EDITABLE_LIMITS:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 100000:
            raise ValueError("Limit harus berupa angka 0 sampai 100.000.")
    elif not isinstance(value, bool):
        raise ValueError("Nilai fitur harus aktif/nonaktif.")
    setattr(plan, field, value)
    plan.updated_by = owner_id
    await session.commit()


async def get_effective_plan(session: AsyncSession, user_id: int) -> str:
    """Return vip for Owner/Admin or active VIP; expiry falls back to Basic."""
    if user_id in get_settings().owner_ids:
        return "owner"
    role = await session.get(UserRole, user_id)
    if role is not None and role.role == "admin":
        return "vip"
    subscription = await session.get(VIPSubscription, user_id)
    if subscription is None:
        return "basic"
    if subscription.expires_at is None or _utc(subscription.expires_at) > datetime.now(timezone.utc):
        return "vip"
    return "basic"


async def claim_vip_grant_event(
    session: AsyncSession,
    owner_id: int,
    chat_id: int,
    message_id: int,
    target_user_id: int,
) -> bool:
    """Reserve a Telegram command idempotency key before applying a VIP grant."""
    existing = await session.scalar(select(VIPGrantEvent.id).where(
        VIPGrantEvent.chat_id == chat_id,
        VIPGrantEvent.message_id == message_id,
    ))
    if existing is not None:
        return False
    session.add(VIPGrantEvent(
        owner_id=owner_id,
        chat_id=chat_id,
        message_id=message_id,
        target_user_id=target_user_id,
    ))
    try:
        await session.flush()
        return True
    except IntegrityError:
        await session.rollback()
        return False


async def grant_vip(
    session: AsyncSession, user_id: int, days: int | None, owner_id: int
) -> VIPSubscription:
    """Grant or extend VIP. days=None means permanent VIP."""
    now = datetime.now(timezone.utc)
    current = await session.get(VIPSubscription, user_id)
    if days is not None and (days < 1 or days > 36500):
        raise ValueError("Durasi VIP harus antara 1 dan 36.500 hari.")
    if days is None:
        expires_at = None
    else:
        start = now
        if current and current.expires_at and _utc(current.expires_at) > now:
            start = _utc(current.expires_at)
        expires_at = start + timedelta(days=days)
    if current is None:
        current = VIPSubscription(
            user_id=user_id, starts_at=now, expires_at=expires_at, granted_by=owner_id
        )
        session.add(current)
    else:
        current.starts_at = now
        current.expires_at = expires_at
        current.granted_by = owner_id
        # A renewed subscription must receive its own future expiry notice.
        current.expired_notified_at = None
    await session.commit()
    await session.refresh(current)
    return current


async def revoke_vip(session: AsyncSession, user_id: int) -> bool:
    subscription = await session.get(VIPSubscription, user_id)
    if subscription is None:
        return False
    await session.delete(subscription)
    await session.commit()
    return True


async def list_vip_subscriptions(session: AsyncSession) -> list[VIPSubscription]:
    return list((await session.scalars(
        select(VIPSubscription).order_by(VIPSubscription.expires_at)
    )).all())
