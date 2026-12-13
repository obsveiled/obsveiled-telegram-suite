import unittest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.keyword_alert.service import (
    add_keyword_rule,
    add_keyword_source,
    attach_keyword_to_source,
    claim_alert_delivery,
    delete_keyword_rule,
    find_keyword_matches,
)


class KeywordAlertServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_keyword_matches_case_insensitively_only_in_selected_source(self):
        async with self.factory() as session:
            source = await add_keyword_source(session, 101, -1001, "WTB Base")
            rule = await add_keyword_rule(session, 101, "Wording")
            await attach_keyword_to_source(session, 101, rule.id, source.id)
            matches = await find_keyword_matches(session, -1001, "Need WORDING for profile")
            other_source = await find_keyword_matches(session, -1002, "Need wording")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].keyword, "Wording")
        self.assertEqual(other_source, [])

    async def test_keyword_must_be_assigned_to_source(self):
        async with self.factory() as session:
            await add_keyword_source(session, 101, -1001, "WTB Base")
            await add_keyword_rule(session, 101, "wording")
            matches = await find_keyword_matches(session, -1001, "wording wanted")
        self.assertEqual(matches, [])

    async def test_same_keyword_is_not_duplicated_for_owner(self):
        async with self.factory() as session:
            first = await add_keyword_rule(session, 101, "  WordIng  ")
            second = await add_keyword_rule(session, 101, "wording")
        self.assertEqual(first.id, second.id)

    async def test_readding_an_inactive_keyword_reactivates_it(self):
        async with self.factory() as session:
            rule = await add_keyword_rule(session, 101, "reactivate me")
            rule.is_active = False
            await session.commit()
            restored = await add_keyword_rule(session, 101, "reactivate me")
        self.assertEqual(restored.id, rule.id)
        self.assertTrue(restored.is_active)

    async def test_keyword_can_be_deleted_by_its_owner(self):
        async with self.factory() as session:
            rule = await add_keyword_rule(session, 101, "remove me")
            removed = await delete_keyword_rule(session, 101, rule.id)
            missing = await delete_keyword_rule(session, 202, rule.id)
        self.assertTrue(removed)
        self.assertFalse(missing)

    async def test_delivery_claim_is_idempotent(self):
        async with self.factory() as session:
            source = await add_keyword_source(session, 101, -1001, "WTB Base")
            rule = await add_keyword_rule(session, 101, "wording")
            await attach_keyword_to_source(session, 101, rule.id, source.id)
            match = (await find_keyword_matches(session, -1001, "Wording needed"))[0]
            first = await claim_alert_delivery(session, match, -1001, 55)
            second = await claim_alert_delivery(session, match, -1001, 55)
        self.assertTrue(first)
        self.assertFalse(second)


if __name__ == "__main__":
    unittest.main()
