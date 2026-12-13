import unittest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, NotificationDestination
from app.monitoring.worker import _deliver_user_notification
from app.plan_service import get_plan, grant_vip


class FakeBot:
    def __init__(self):
        self.chat_ids = []

    async def send_message(self, chat_id, text, **kwargs):
        self.chat_ids.append(chat_id)


class NotificationPlanDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def _add_destinations(self, session, owner_id):
        session.add_all([
            NotificationDestination(
                owner_id=owner_id,
                chat_id=-1000001,
                chat_title="Group",
                destination_type="group",
            ),
            NotificationDestination(
                owner_id=owner_id,
                chat_id=-1000002,
                chat_title="Channel",
                destination_type="channel",
            ),
        ])
        await session.commit()

    async def test_basic_only_receives_dm_not_group_or_channel(self):
        bot = FakeBot()
        async with self.factory() as session:
            await self._add_destinations(session, 101)
            delivered = await _deliver_user_notification(
                bot, session, 101, "notice", "request_board"
            )

        self.assertTrue(delivered)
        self.assertEqual(bot.chat_ids, [101])

    async def test_vip_can_receive_dm_group_and_channel(self):
        bot = FakeBot()
        async with self.factory() as session:
            await grant_vip(session, 202, None, 999)
            await self._add_destinations(session, 202)
            delivered = await _deliver_user_notification(
                bot, session, 202, "notice", "request_board"
            )

        self.assertTrue(delivered)
        self.assertEqual(bot.chat_ids, [202, -1000001, -1000002])

    async def test_disabled_request_board_feature_sends_nothing(self):
        bot = FakeBot()
        async with self.factory() as session:
            plan = await get_plan(session, "basic")
            plan.request_board = False
            await session.commit()
            await self._add_destinations(session, 101)
            delivered = await _deliver_user_notification(
                bot, session, 101, "notice", "request_board"
            )

        self.assertFalse(delivered)
        self.assertEqual(bot.chat_ids, [])


if __name__ == "__main__":
    unittest.main()
