import unittest

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.plan_service import get_plan
from app.keyword_alert.service import (
    add_keyword_rule,
    add_keyword_source,
    attach_keyword_to_source,
    claim_alert_delivery,
    delete_keyword_rule,
    find_keyword_matches,
    has_delivered_message_for_owner,
    text_matches_keyword,
)


class KeywordAlertServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as session:
            plan = await get_plan(session, "basic")
            plan.keyword_alert = True
            plan.max_keyword_sources = 5
            plan.max_keywords = 20
            await session.commit()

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

    async def test_keyword_applies_to_active_owner_sources(self):
        async with self.factory() as session:
            await add_keyword_source(session, 101, -1001, "WTB Base")
            await add_keyword_rule(session, 101, "wording")
            matches = await find_keyword_matches(session, -1001, "wording wanted")
        self.assertEqual(len(matches), 1)

    async def test_plan_source_limit_suspends_sources_beyond_quota(self):
        async with self.factory() as session:
            plan = await get_plan(session, "basic")
            plan.max_keyword_sources = 1
            await session.commit()
            first_source = await add_keyword_source(session, 101, -1001, "First")
            second_source = await add_keyword_source(session, 101, -1002, "Second")
            rule = await add_keyword_rule(session, 101, "wanted")
            await attach_keyword_to_source(session, 101, rule.id, first_source.id)
            await attach_keyword_to_source(session, 101, rule.id, second_source.id)
            first_matches = await find_keyword_matches(session, -1001, "wanted")
            second_matches = await find_keyword_matches(session, -1002, "wanted")
        self.assertEqual(len(first_matches), 1)
        self.assertEqual(second_matches, [])

    async def test_plan_keyword_limit_suspends_rules_beyond_quota(self):
        async with self.factory() as session:
            plan = await get_plan(session, "basic")
            plan.max_keywords = 1
            await session.commit()
            source = await add_keyword_source(session, 101, -1001, "WTB Base")
            first_rule = await add_keyword_rule(session, 101, "first")
            second_rule = await add_keyword_rule(session, 101, "second")
            await attach_keyword_to_source(session, 101, first_rule.id, source.id)
            await attach_keyword_to_source(session, 101, second_rule.id, source.id)
            matches = await find_keyword_matches(session, -1001, "second")
        self.assertEqual(matches, [])

    async def test_disabled_keyword_alert_plan_sends_no_matches(self):
        async with self.factory() as session:
            plan = await get_plan(session, "basic")
            plan.keyword_alert = False
            await session.commit()
            source = await add_keyword_source(session, 101, -1001, "WTB Base")
            rule = await add_keyword_rule(session, 101, "wording")
            await attach_keyword_to_source(session, 101, rule.id, source.id)
            matches = await find_keyword_matches(session, -1001, "wording")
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


    async def test_whole_word_vs_substring_case_insensitive(self):
        self.assertTrue(text_matches_keyword("Need art commission", "art", "whole_word"))
        self.assertTrue(text_matches_keyword("Need ART!", "art", "whole_word"))
        self.assertFalse(text_matches_keyword("Need cartoon style", "art", "whole_word"))
        self.assertFalse(text_matches_keyword("Need cartoon style", "art", "substring"))

    async def test_whole_word_rule_in_find_matches(self):
        async with self.factory() as session:
            source = await add_keyword_source(session, 101, -1001, "Menfess Base")
            rule = await add_keyword_rule(session, 101, "art", match_mode="whole_word")
            await attach_keyword_to_source(session, 101, rule.id, source.id)
            no_match = await find_keyword_matches(session, -1001, "Looking for cartoon icon")
            yes_match = await find_keyword_matches(session, -1001, "Looking for ART icon")
        self.assertEqual(no_match, [])
        self.assertEqual(len(yes_match), 1)

    async def test_banned_keyword_suppresses_positive_match(self):
        async with self.factory() as session:
            source = await add_keyword_source(session, 101, -1001, "Menfess Base")
            pos = await add_keyword_rule(session, 101, "muse")
            await attach_keyword_to_source(session, 101, pos.id, source.id)
            await add_keyword_rule(session, 101, "scam", is_banned=True)
            suppressed = await find_keyword_matches(session, -1001, "Need muse edit, no SCAM")
            allowed = await find_keyword_matches(session, -1001, "Need muse edit asap")
        self.assertEqual(suppressed, [])
        self.assertEqual(len(allowed), 1)

    async def test_has_delivered_message_for_owner_blocks_second_notif(self):
        async with self.factory() as session:
            source = await add_keyword_source(session, 101, -1001, "Menfess Base")
            r1 = await add_keyword_rule(session, 101, "icon")
            r2 = await add_keyword_rule(session, 101, "banner")
            await attach_keyword_to_source(session, 101, r1.id, source.id)
            await attach_keyword_to_source(session, 101, r2.id, source.id)
            matches = await find_keyword_matches(session, -1001, "icon + banner")
            self.assertEqual(len(matches), 2)
            self.assertFalse(await has_delivered_message_for_owner(session, 101, -1001, 77))
            self.assertTrue(await claim_alert_delivery(session, matches[0], -1001, 77))
            self.assertTrue(await has_delivered_message_for_owner(session, 101, -1001, 77))


if __name__ == "__main__":
    unittest.main()
