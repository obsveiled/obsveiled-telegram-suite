import unittest

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, RequestBoard, RequestEntry
from app.request_board.archive_service import process_board_snapshot


class RequestArchiveServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as session:
            board = RequestBoard(
                owner_id=1001,
                chat_id=-100123,
                message_id=77,
                source_name="MasterPoll Test",
            )
            session.add(board)
            await session.commit()
            self.board_id = board.id

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def _entries(self):
        async with self.factory() as session:
            return list((await session.scalars(
                select(RequestEntry).where(RequestEntry.board_id == self.board_id)
            )).all())

    async def test_archives_initial_snapshot_and_only_new_top_entries(self):
        async with self.factory() as session:
            first = await process_board_snapshot(
                session, self.board_id, "👤 A\n👤 B\n👤 C", 77
            )
        self.assertEqual(first.archived_count, 3)
        async with self.factory() as session:
            second = await process_board_snapshot(
                session, self.board_id, "👤 X\n👤 A\n👤 B", 77
            )
        self.assertEqual(second.archived_count, 1)
        self.assertEqual(second.new_entries, ("X",))
        self.assertTrue(second.continuity_confirmed)
        self.assertEqual([item.entry_text for item in await self._entries()], ["A", "B", "C", "X"])

    async def test_repeated_identical_request_can_be_archived_as_new_occurrence(self):
        async with self.factory() as session:
            await process_board_snapshot(session, self.board_id, "👤 A\n👤 B", 77)
        async with self.factory() as session:
            result = await process_board_snapshot(
                session, self.board_id, "👤 A\n👤 A\n👤 B", 77
            )
        self.assertEqual(result.archived_count, 1)
        self.assertEqual(len(await self._entries()), 3)

    async def test_identical_update_is_idempotent(self):
        async with self.factory() as session:
            await process_board_snapshot(session, self.board_id, "👤 A\n👤 B", 77)
        async with self.factory() as session:
            result = await process_board_snapshot(
                session, self.board_id, "👤 A\n👤 B", 77
            )
        self.assertEqual(result.archived_count, 0)
        self.assertEqual(result.new_entries, ())
        self.assertEqual(len(await self._entries()), 2)

    async def test_no_overlap_is_archived_with_gap_warning(self):
        async with self.factory() as session:
            await process_board_snapshot(session, self.board_id, "👤 old A\n👤 old B", 77)
        async with self.factory() as session:
            result = await process_board_snapshot(
                session, self.board_id, "👤 new X\n👤 new Y", 77
            )
        self.assertEqual(result.archived_count, 2)
        self.assertEqual(result.new_entries, ("new X", "new Y"))
        self.assertTrue(result.gap_detected)
        self.assertFalse(result.continuity_confirmed)
        entries = await self._entries()
        old_entries = [item for item in entries if item.entry_text.startswith("old")]
        new_entries = [item for item in entries if item.entry_text.startswith("new")]
        self.assertTrue(all(item.continuity_confirmed for item in old_entries))
        self.assertTrue(all(not item.continuity_confirmed for item in new_entries))


if __name__ == "__main__":
    unittest.main()
