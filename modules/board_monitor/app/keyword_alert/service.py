"""Keyword Alert source/rule management and realtime message matching."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import (
    KeywordAlertDelivery,
    KeywordRule,
    KeywordRuleSource,
    KeywordSource,
)
from app.plan_service import get_effective_plan, get_plan


@dataclass(frozen=True)
class KeywordMatch:
    owner_id: int
    rule_id: int
    keyword: str
    source_id: int
    source_title: str
    source_username: str | None


async def add_keyword_source(
    session: AsyncSession,
    owner_id: int,
    chat_id: int,
    chat_title: str,
    monitoring_identity: str = "system",
    chat_username: str | None = None,
) -> KeywordSource:
    existing = await session.scalar(select(KeywordSource).where(
        KeywordSource.owner_id == owner_id,
        KeywordSource.chat_id == chat_id,
    ))
    if existing:
        existing.chat_title = chat_title
        existing.chat_username = chat_username
        existing.monitoring_identity = monitoring_identity
        existing.is_active = True
        await session.commit()
        return existing
    source = KeywordSource(
        owner_id=owner_id,
        chat_id=chat_id,
        chat_title=chat_title,
        chat_username=chat_username,
        monitoring_identity=monitoring_identity,
    )
    session.add(source)
    await session.commit()
    await session.refresh(source)
    return source


async def add_keyword_rule(
    session: AsyncSession, owner_id: int, keyword: str
) -> KeywordRule:
    cleaned = " ".join(keyword.split())
    if not cleaned or len(cleaned) > 256:
        raise ValueError("Keyword harus berisi 1–256 karakter.")
    normalized = cleaned.casefold()
    existing = await session.scalar(select(KeywordRule).where(
        KeywordRule.owner_id == owner_id,
        KeywordRule.normalized_keyword == normalized,
    ))
    if existing:
        if not existing.is_active:
            existing.is_active = True
            await session.commit()
        return existing
    rule = KeywordRule(
        owner_id=owner_id,
        keyword=cleaned,
        normalized_keyword=normalized,
    )
    session.add(rule)
    await session.commit()
    await session.refresh(rule)
    return rule


async def attach_keyword_to_source(
    session: AsyncSession, owner_id: int, rule_id: int, source_id: int
) -> None:
    rule = await session.get(KeywordRule, rule_id)
    source = await session.get(KeywordSource, source_id)
    if rule is None or source is None or rule.owner_id != owner_id or source.owner_id != owner_id:
        raise ValueError("Keyword dan sumber harus dimiliki oleh pengguna yang sama.")
    existing = await session.get(KeywordRuleSource, (rule_id, source_id))
    if existing is None:
        session.add(KeywordRuleSource(rule_id=rule_id, source_id=source_id))
        await session.commit()


async def find_keyword_matches(
    session: AsyncSession,
    chat_id: int,
    message_text: str | None,
    monitoring_identity: str | None = None,
) -> list[KeywordMatch]:
    """Return active user rules matching a new source message (case-insensitive substring)."""
    if not message_text:
        return []
    query = (
        select(KeywordRule, KeywordSource)
        .join(KeywordRuleSource, KeywordRuleSource.rule_id == KeywordRule.id)
        .join(KeywordSource, KeywordSource.id == KeywordRuleSource.source_id)
        .where(
            KeywordSource.chat_id == chat_id,
            KeywordSource.is_active.is_(True),
            KeywordRule.is_active.is_(True),
        )
    )
    if monitoring_identity is not None:
        query = query.where(KeywordSource.monitoring_identity == monitoring_identity)
    rows = (await session.execute(query)).all()
    if not rows:
        return []

    # Apply current plan limits at delivery time as well as at setup time. This
    # keeps existing sources/rules from bypassing a downgrade or Owner limit edit.
    allowed_sources: dict[int, set[int]] = {}
    allowed_rules: dict[int, set[int]] = {}
    for owner_id in {rule.owner_id for rule, _source in rows}:
        plan_name = await get_effective_plan(session, owner_id)
        plan = await get_plan(session, plan_name)
        if not plan.keyword_alert or plan.max_keyword_sources <= 0 or plan.max_keywords <= 0:
            allowed_sources[owner_id] = set()
            allowed_rules[owner_id] = set()
            continue
        source_ids = list((await session.scalars(
            select(KeywordSource.id)
            .where(
                KeywordSource.owner_id == owner_id,
                KeywordSource.is_active.is_(True),
            )
            .order_by(KeywordSource.id)
            .limit(plan.max_keyword_sources)
        )).all())
        rule_ids = list((await session.scalars(
            select(KeywordRule.id)
            .where(KeywordRule.owner_id == owner_id)
            .order_by(KeywordRule.id)
            .limit(plan.max_keywords)
        )).all())
        allowed_sources[owner_id] = set(source_ids)
        allowed_rules[owner_id] = set(rule_ids)

    folded_text = message_text.casefold()
    matches = []
    for rule, source in rows:
        if source.id not in allowed_sources.get(rule.owner_id, set()):
            continue
        if rule.id not in allowed_rules.get(rule.owner_id, set()):
            continue
        if rule.normalized_keyword in folded_text:
            matches.append(KeywordMatch(
                owner_id=rule.owner_id,
                rule_id=rule.id,
                keyword=rule.keyword,
                source_id=source.id,
                source_title=source.chat_title,
                source_username=source.chat_username,
            ))
    return matches


async def claim_alert_delivery(
    session: AsyncSession,
    match: KeywordMatch,
    chat_id: int,
    message_id: int,
) -> bool:
    """Atomically claim an alert delivery key; false means it was already claimed."""
    existing = await session.scalar(select(KeywordAlertDelivery.id).where(
        KeywordAlertDelivery.rule_id == match.rule_id,
        KeywordAlertDelivery.chat_id == chat_id,
        KeywordAlertDelivery.message_id == message_id,
    ))
    if existing is not None:
        return False
    session.add(KeywordAlertDelivery(
        rule_id=match.rule_id,
        owner_id=match.owner_id,
        chat_id=chat_id,
        message_id=message_id,
        delivered_at=datetime.now(timezone.utc),
    ))
    try:
        await session.commit()
        return True
    except IntegrityError:
        await session.rollback()
        return False


async def release_alert_delivery(
    session: AsyncSession,
    match: KeywordMatch,
    chat_id: int,
    message_id: int,
) -> None:
    """Release a claimed idempotency key when Telegram delivery fails."""
    record = await session.scalar(select(KeywordAlertDelivery).where(
        KeywordAlertDelivery.rule_id == match.rule_id,
        KeywordAlertDelivery.chat_id == chat_id,
        KeywordAlertDelivery.message_id == message_id,
    ))
    if record is not None:
        await session.delete(record)
        await session.commit()


async def delete_keyword_rule(
    session: AsyncSession, owner_id: int, rule_id: int
) -> bool:
    """Delete one of the caller's keywords and all of its source assignments."""
    rule = await session.get(KeywordRule, rule_id)
    if rule is None or rule.owner_id != owner_id:
        return False
    await session.execute(delete(KeywordRuleSource).where(
        KeywordRuleSource.rule_id == rule_id
    ))
    await session.delete(rule)
    await session.commit()
    return True
