import unittest
from unittest.mock import patch

from aiogram.fsm.storage.base import BaseStorage, StorageKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.fsm_storage import FSMRecord, PersistentFSMStorage, _serialize_key


class PersistentFSMStorageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.storage = PersistentFSMStorage()
        self.factory_patch = patch("app.fsm_storage.get_session_factory", return_value=self.factory)
        self.factory_patch.start()

    async def asyncTearDown(self):
        self.factory_patch.stop()
        await self.engine.dispose()

    def test_storage_implements_aiogram_storage_contract(self):
        self.assertIsInstance(self.storage, BaseStorage)

    def test_storage_key_is_stable_and_separates_users(self):
        first = StorageKey(bot_id=1, chat_id=10, user_id=20)
        same = StorageKey(bot_id=1, chat_id=10, user_id=20)
        other = StorageKey(bot_id=1, chat_id=10, user_id=21)
        self.assertEqual(_serialize_key(first), _serialize_key(same))
        self.assertNotEqual(_serialize_key(first), _serialize_key(other))

    async def test_state_and_data_survive_storage_recreation(self):
        key = StorageKey(bot_id=1, chat_id=10, user_id=20)
        await self.storage.set_state(key, "RequestBoard:waiting_for_link")
        await self.storage.set_data(key, {"board_name": "Main", "chat_id": -100123})

        restarted_storage = PersistentFSMStorage()
        self.assertEqual(
            await restarted_storage.get_state(key),
            "RequestBoard:waiting_for_link",
        )
        self.assertEqual(
            await restarted_storage.get_data(key),
            {"board_name": "Main", "chat_id": -100123},
        )

    async def test_data_is_isolated_between_users(self):
        first = StorageKey(bot_id=1, chat_id=10, user_id=20)
        second = StorageKey(bot_id=1, chat_id=10, user_id=21)
        await self.storage.set_data(first, {"private": "first"})
        await self.storage.set_data(second, {"private": "second"})
        self.assertEqual(await self.storage.get_data(first), {"private": "first"})
        self.assertEqual(await self.storage.get_data(second), {"private": "second"})

    async def test_clear_state_does_not_leave_state_or_data(self):
        key = StorageKey(bot_id=1, chat_id=10, user_id=20)
        await self.storage.set_state(key, "Example:waiting")
        await self.storage.set_data(key, {"value": "temporary"})
        await self.storage.set_state(key, None)
        await self.storage.set_data(key, {})
        self.assertIsNone(await self.storage.get_state(key))
        self.assertEqual(await self.storage.get_data(key), {})
        async with self.factory() as session:
            self.assertIsNone(await session.get(FSMRecord, _serialize_key(key)))


if __name__ == "__main__":
    unittest.main()
