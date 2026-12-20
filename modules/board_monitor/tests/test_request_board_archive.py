import unittest

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, RequestBoard, RequestEntry, _apply_sqlite_column_migrations
from app.request_board.archive_service import process_board_snapshot


class RequestBoardArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            await connection.run_sync(_apply_sqlite_column_migrations)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_soft_delete_marks_removed_entry_without_deleting_row(self):
        async with self.factory() as session:
            board = RequestBoard(
                owner_id=101,
                chat_id=-100123,
                message_id=55,
                source_name="Lunox art",
                chat_username="LunoxArt",
                last_snapshot_json='["req satu", "req dua"]',
            )
            session.add(board)
            await session.commit()
            await session.refresh(board)
            session.add(RequestEntry(
                board_id=board.id,
                entry_text="req satu",
                source_message_id=55,
            ))
            session.add(RequestEntry(
                board_id=board.id,
                entry_text="req dua",
                source_message_id=55,
            ))
            await session.commit()

            board_text = "📝 Judul\n👤 req tiga\n👤 req satu"
            result = await process_board_snapshot(session, board.id, board_text, 55)
            rows = list((await session.scalars(
                select(RequestEntry).where(RequestEntry.board_id == board.id)
            )).all())

        self.assertEqual(result.new_entries, ("req tiga",))
        self.assertEqual(result.deleted_entries, ("req dua",))
        by_text = {row.entry_text: row for row in rows}
        self.assertEqual(len(rows), 3)
        self.assertFalse(by_text["req satu"].is_deleted)
        self.assertFalse(by_text["req tiga"].is_deleted)
        self.assertTrue(by_text["req dua"].is_deleted)
        self.assertIsNotNone(by_text["req dua"].deleted_at)


if __name__ == "__main__":
    unittest.main()
