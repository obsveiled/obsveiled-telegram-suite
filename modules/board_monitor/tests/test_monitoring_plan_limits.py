import unittest
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, RequestBoard, TelegramUser
from app.monitoring.worker import _allowed_request_board_ids, _user_template_context
from app.plan_service import get_plan, grant_vip


class MonitoringPlanLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.basic_ids = []
        self.vip_ids = []
        async with self.factory() as session:
            basic = await get_plan(session, "basic")
            vip = await get_plan(session, "vip")
            basic.max_boards = 3
            vip.max_boards = 15
            await session.commit()

            for index in range(4):
                board = RequestBoard(
                    owner_id=101,
                    chat_id=-1001010 - index,
                    message_id=1,
                    source_name=f"Basic {index}",
                )
                session.add(board)
                await session.flush()
                self.basic_ids.append(board.id)

            for index in range(16):
                board = RequestBoard(
                    owner_id=202,
                    chat_id=-1002020 - index,
                    message_id=1,
                    source_name=f"VIP {index}",
                )
                session.add(board)
                await session.flush()
                self.vip_ids.append(board.id)

            await session.commit()
            await grant_vip(session, 202, None, 999)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_worker_only_processes_boards_within_basic_and_vip_limits(self):
        async with self.factory() as session:
            allowed = await _allowed_request_board_ids(session)

        self.assertEqual(allowed.intersection(self.basic_ids), set(self.basic_ids[:3]))
        self.assertEqual(allowed.intersection(self.vip_ids), set(self.vip_ids[:15]))

    async def test_disabling_request_board_feature_suspends_existing_boards(self):
        async with self.factory() as session:
            basic = await get_plan(session, "basic")
            basic.request_board = False
            await session.commit()
            allowed = await _allowed_request_board_ids(session)

        self.assertEqual(allowed.intersection(self.basic_ids), set())
        self.assertEqual(allowed.intersection(self.vip_ids), set(self.vip_ids[:15]))

    async def test_notification_context_uses_real_profile_and_safe_mention(self):
        async with self.factory() as session:
            session.add(TelegramUser(
                telegram_id=303,
                first_name="<Obsve>",
                last_name="Tester",
                username="obsve_test",
                language_code="id",
                first_seen_at=datetime.now(timezone.utc),
                last_seen_at=datetime.now(timezone.utc),
            ))
            await session.commit()
            context = await _user_template_context(
                session,
                303,
                datetime(2026, 12, 13, 10, 30, tzinfo=timezone.utc),
                "vip",
            )

        self.assertEqual(context["NAME"], "<Obsve>")
        self.assertEqual(context["SURNAME"], "Tester")
        self.assertEqual(context["USERNAME"], "obsve_test")
        self.assertEqual(context["LANG"], "id")
        self.assertEqual(context["PLAN"], "Vip")
        self.assertIn("&lt;Obsve&gt; Tester", context["MENTION"])


if __name__ == "__main__":
    unittest.main()
