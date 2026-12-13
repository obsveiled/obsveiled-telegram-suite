import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, VIPSubscription
from app.plan_service import (
    claim_vip_grant_event,
    ensure_default_plans,
    get_effective_plan,
    get_plan,
    grant_vip,
    revoke_vip,
    update_plan_value,
)


class PlanServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_defaults_match_agreed_board_and_delivery_limits(self):
        async with self.factory() as session:
            await ensure_default_plans(session)
            basic = await get_plan(session, "basic")
            vip = await get_plan(session, "vip")
            self.assertEqual(basic.max_boards, 3)
            self.assertEqual(vip.max_boards, 15)
            self.assertTrue(basic.allow_dm)
            self.assertFalse(basic.allow_groups)
            self.assertFalse(basic.allow_channels)
            self.assertTrue(vip.allow_groups)
            self.assertTrue(vip.allow_channels)

    async def test_owner_can_change_limits_without_reseeding_overwrite(self):
        async with self.factory() as session:
            await ensure_default_plans(session)
            await update_plan_value(session, "basic", "max_keywords", 7, 99)
            await ensure_default_plans(session)
            basic = await get_plan(session, "basic")
            self.assertEqual(basic.max_keywords, 7)
            self.assertEqual(basic.updated_by, 99)

    async def test_vip_grant_and_revoke(self):
        async with self.factory() as session:
            self.assertEqual(await get_effective_plan(session, 123), "basic")
            await grant_vip(session, 123, 30, 99)
            self.assertEqual(await get_effective_plan(session, 123), "vip")
            await revoke_vip(session, 123)
            self.assertEqual(await get_effective_plan(session, 123), "basic")

    async def test_permanent_vip_has_no_expiry(self):
        async with self.factory() as session:
            subscription = await grant_vip(session, 456, None, 99)
            self.assertIsNone(subscription.expires_at)
            self.assertEqual(await get_effective_plan(session, 456), "vip")

    async def test_vip_renewal_resets_previous_expiry_notification(self):
        now = datetime.now(timezone.utc)
        async with self.factory() as session:
            session.add(VIPSubscription(
                user_id=789,
                starts_at=now - timedelta(days=31),
                expires_at=now - timedelta(days=1),
                expired_notified_at=now - timedelta(hours=1),
                granted_by=99,
            ))
            await session.commit()
            renewed = await grant_vip(session, 789, 30, 99)
            self.assertIsNone(renewed.expired_notified_at)
            self.assertEqual(await get_effective_plan(session, 789), "vip")

    async def test_vip_grant_command_event_is_idempotent(self):
        async with self.factory() as session:
            claimed = await claim_vip_grant_event(session, 99, 99, 1234, 456)
            self.assertTrue(claimed)
            await grant_vip(session, 456, 30, 99)
            duplicate = await claim_vip_grant_event(session, 99, 99, 1234, 456)
            self.assertFalse(duplicate)


if __name__ == "__main__":
    unittest.main()
