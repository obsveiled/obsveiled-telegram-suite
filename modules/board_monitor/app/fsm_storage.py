"""Database-backed aiogram FSM storage for restart-safe conversations."""
from __future__ import annotations

import json

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey, StateType
from sqlalchemy import String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base, get_session_factory


class FSMRecord(Base):
    __tablename__ = "fsm_records"

    key: Mapped[str] = mapped_column(String(512), primary_key=True)
    state: Mapped[str | None] = mapped_column(String(256), nullable=True)
    data_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)


def _serialize_key(key: StorageKey) -> str:
    return json.dumps(
        {
            "bot_id": key.bot_id,
            "chat_id": key.chat_id,
            "user_id": key.user_id,
            "thread_id": key.thread_id,
            "business_connection_id": key.business_connection_id,
            "destiny": key.destiny,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


class PersistentFSMStorage(BaseStorage):
    """Persist FSM state and data in the same database as Board Monitor."""

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        value = state.state if isinstance(state, State) else state
        factory = get_session_factory()
        async with factory() as session:
            record = await session.get(FSMRecord, _serialize_key(key))
            if record is None:
                record = FSMRecord(key=_serialize_key(key), state=value, data_json="{}")
                session.add(record)
            elif value is None and record.data_json.strip() in {"", "{}"}:
                await session.delete(record)
            else:
                record.state = value
            await session.commit()

    async def get_state(self, key: StorageKey) -> str | None:
        factory = get_session_factory()
        async with factory() as session:
            record = await session.get(FSMRecord, _serialize_key(key))
            return record.state if record else None

    async def set_data(self, key: StorageKey, data: dict) -> None:
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        factory = get_session_factory()
        async with factory() as session:
            record = await session.get(FSMRecord, _serialize_key(key))
            if record is None:
                record = FSMRecord(key=_serialize_key(key), state=None, data_json=encoded)
                session.add(record)
            elif not data and record.state is None:
                await session.delete(record)
            else:
                record.data_json = encoded
            await session.commit()

    async def get_data(self, key: StorageKey) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            record = await session.get(FSMRecord, _serialize_key(key))
            if record is None:
                return {}
            try:
                data = json.loads(record.data_json)
            except (TypeError, json.JSONDecodeError):
                return {}
            return data if isinstance(data, dict) else {}

    async def close(self) -> None:
        # The shared SQLAlchemy engine is owned by suite_runtime.
        return None
