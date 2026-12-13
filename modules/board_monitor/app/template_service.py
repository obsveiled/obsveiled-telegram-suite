"""Database-backed operations for Owner-editable bot message templates."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import MessageTemplate
from app.templates import (
    TEMPLATE_SPECS,
    get_default_template,
    render_template,
    validate_template,
)


async def ensure_default_templates(session: AsyncSession) -> None:
    """Insert missing built-in templates without overwriting Owner customizations."""
    existing = set((await session.scalars(select(MessageTemplate.key))).all())
    for key, spec in TEMPLATE_SPECS.items():
        if key not in existing:
            session.add(MessageTemplate(key=key, body=spec.default))
    await session.commit()


async def get_template_body(session: AsyncSession, key: str) -> str:
    if key not in TEMPLATE_SPECS:
        raise KeyError(f"Unknown message template: {key}")
    record = await session.scalar(
        select(MessageTemplate).where(MessageTemplate.key == key)
    )
    return record.body if record else get_default_template(key)


async def save_template(
    session: AsyncSession,
    key: str,
    body: str,
    owner_id: int,
) -> None:
    """Validate and persist a complete template replacement."""
    errors = validate_template(key, body)
    if errors:
        raise ValueError("\\n".join(errors))
    record = await session.scalar(
        select(MessageTemplate).where(MessageTemplate.key == key)
    )
    if record is None:
        record = MessageTemplate(key=key, body=body, updated_by=owner_id)
        session.add(record)
    else:
        record.body = body
        record.updated_by = owner_id
    await session.commit()


async def reset_template(session: AsyncSession, key: str) -> None:
    """Remove a customization so the built-in default is used again."""
    if key not in TEMPLATE_SPECS:
        raise KeyError(f"Unknown message template: {key}")
    record = await session.scalar(
        select(MessageTemplate).where(MessageTemplate.key == key)
    )
    if record is not None:
        await session.delete(record)
        await session.commit()


async def render_message(
    session: AsyncSession,
    key: str,
    context: dict,
) -> str:
    body = await get_template_body(session, key)
    return render_template(key, body, context)
