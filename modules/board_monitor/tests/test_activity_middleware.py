import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, TelegramUser
from app.middleware import UserActivityMiddleware


class UserActivityMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def _handler(self, event, data):
        return "handled"

    async def test_updates_last_seen_for_registered_user(self):
        zone = ZoneInfo("Asia/Jakarta")
        old = datetime.now(zone) - timedelta(minutes=5)
        async with self.factory() as session:
            session.add(TelegramUser(
                telegram_id=42,
                username="old_name",
                first_name="Old",
                last_name="",
                language_code="id",
                first_seen_at=old,
                last_seen_at=old,
            ))
            await session.commit()

        event = SimpleNamespace(from_user=SimpleNamespace(
            id=42, username="new_name", first_name="New", last_name="User", language_code="id"
        ))
        with patch("app.middleware.get_session_factory", return_value=self.factory), patch(
            "app.middleware.get_settings", return_value=SimpleNamespace(timezone="Asia/Jakarta")
        ):
            result = await UserActivityMiddleware()(self._handler, event, {})

        self.assertEqual(result, "handled")
        async with self.factory() as session:
            user = await session.get(TelegramUser, 42)
            self.assertEqual(user.username, "new_name")
            self.assertEqual(user.first_name, "New")
            self.assertEqual(user.last_name, "User")
            self.assertGreater(user.last_seen_at.replace(tzinfo=zone), old)

    async def test_does_not_create_users_before_start(self):
        event = SimpleNamespace(from_user=SimpleNamespace(
            id=99, username="new_user", first_name="New", last_name="", language_code="id"
        ))
        with patch("app.middleware.get_session_factory", return_value=self.factory), patch(
            "app.middleware.get_settings", return_value=SimpleNamespace(timezone="Asia/Jakarta")
        ):
            await UserActivityMiddleware()(self._handler, event, {})
        async with self.factory() as session:
            self.assertIsNone(await session.get(TelegramUser, 99))


if __name__ == "__main__":
    unittest.main()
