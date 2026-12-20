"""Unit tests for Stage 4: Rank hierarchy, Force Join rules, Support mapping, and Broadcast logs."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import tempfile
import unittest

from app import database
from app.access_service import (
    RANK_ADMIN,
    RANK_BASIC,
    RANK_OWNER,
    RANK_VIP,
    count_users_by_rank,
    get_user_rank,
    grant_admin,
    is_staff,
    list_user_ids_by_rank,
    revoke_admin,
)
from app.config import get_settings
from app.database import BroadcastLog, SupportMessage, TelegramUser, close_database, get_session_factory, init_database
from app.force_join_service import (
    add_force_join_channel,
    delete_force_join_channel,
    is_member_status_allowed,
    is_rule_active_now,
    list_active_force_join_channels,
    normalize_chat_ref,
    toggle_force_join_channel,
)
from app.plan_service import get_effective_plan, grant_vip


class Stage4ServicesTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db = os.environ.get("DATABASE_URL")
        self._old_owners = os.environ.get("OWNER_TELEGRAM_IDS")
        db_path = os.path.join(self._tmpdir.name, "stage4_test.db")
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
        os.environ["OWNER_TELEGRAM_IDS"] = "7992889146"
        get_settings.cache_clear()
        await close_database()
        await init_database()

    async def asyncTearDown(self) -> None:
        await close_database()
        if self._old_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = self._old_db
        if self._old_owners is None:
            os.environ.pop("OWNER_TELEGRAM_IDS", None)
        else:
            os.environ["OWNER_TELEGRAM_IDS"] = self._old_owners
        get_settings.cache_clear()
        self._tmpdir.cleanup()

    async def _seed_user(self, session, uid: int, username: str) -> None:
        now = datetime.now(timezone.utc)
        session.add(TelegramUser(
            telegram_id=uid,
            username=username,
            first_name=username.capitalize(),
            last_name="",
            language_code="id",
            first_seen_at=now,
            last_seen_at=now,
        ))
        await session.commit()

    async def test_rank_hierarchy_and_effective_plan(self) -> None:
        factory = get_session_factory()
        async with factory() as session:
            await self._seed_user(session, 7992889146, "owner")
            await self._seed_user(session, 2001, "admin_user")
            await self._seed_user(session, 3001, "vip_user")
            await self._seed_user(session, 4001, "basic_user")

            await grant_admin(session, 2001, 7992889146)
            await grant_vip(session, 3001, 7, 7992889146)

            self.assertEqual(await get_user_rank(session, 7992889146), RANK_OWNER)
            self.assertEqual(await get_user_rank(session, 2001), RANK_ADMIN)
            self.assertEqual(await get_user_rank(session, 3001), RANK_VIP)
            self.assertEqual(await get_user_rank(session, 4001), RANK_BASIC)

            self.assertTrue(await is_staff(session, 7992889146))
            self.assertTrue(await is_staff(session, 2001))
            self.assertFalse(await is_staff(session, 3001))
            self.assertFalse(await is_staff(session, 4001))

            self.assertEqual(await get_effective_plan(session, 7992889146), "owner")
            self.assertEqual(await get_effective_plan(session, 2001), "vip")
            self.assertEqual(await get_effective_plan(session, 3001), "vip")
            self.assertEqual(await get_effective_plan(session, 4001), "basic")

            counts = await count_users_by_rank(session)
            self.assertEqual(counts, {RANK_OWNER: 1, RANK_ADMIN: 1, RANK_VIP: 1, RANK_BASIC: 1})
            self.assertEqual(await list_user_ids_by_rank(session, "all"), [2001, 3001, 4001, 7992889146])
            self.assertEqual(await list_user_ids_by_rank(session, "vip"), [3001])
            self.assertEqual(await list_user_ids_by_rank(session, "admin"), [2001])

            with self.assertRaises(ValueError):
                await grant_admin(session, 7992889146, 7992889146)

            self.assertTrue(await revoke_admin(session, 2001))
            self.assertEqual(await get_user_rank(session, 2001), RANK_BASIC)
            self.assertFalse(await revoke_admin(session, 2001))

    async def test_force_join_helpers_and_lifecycle(self) -> None:
        self.assertEqual(normalize_chat_ref("@obsveiled"), "@obsveiled")
        self.assertEqual(normalize_chat_ref("https://t.me/obsveiled/"), "@obsveiled")
        self.assertEqual(normalize_chat_ref("-1001234567890"), "-1001234567890")
        with self.assertRaises(ValueError):
            normalize_chat_ref("bukan_link")

        self.assertTrue(is_member_status_allowed("member"))
        self.assertTrue(is_member_status_allowed("administrator"))
        self.assertTrue(is_member_status_allowed("creator"))
        self.assertTrue(is_member_status_allowed("restricted", is_member=True))
        self.assertFalse(is_member_status_allowed("restricted", is_member=False))
        self.assertFalse(is_member_status_allowed("left"))
        self.assertFalse(is_member_status_allowed("kicked"))

        factory = get_session_factory()
        async with factory() as session:
            perm = await add_force_join_channel(session, "@obsveiled", 7992889146, days=None, title="Obsveiled")
            temp = await add_force_join_channel(session, "@tempchan", 7992889146, days=3, title="Temp")
            self.assertIsNone(perm.expires_at)
            self.assertEqual(perm.invite_url, "https://t.me/obsveiled")
            self.assertEqual(len(await list_active_force_join_channels(session)), 2)

            temp.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
            await session.commit()
            self.assertFalse(is_rule_active_now(temp))
            self.assertEqual(len(await list_active_force_join_channels(session)), 1)

            toggled = await toggle_force_join_channel(session, perm.id)
            self.assertFalse(toggled.is_active)
            self.assertEqual(len(await list_active_force_join_channels(session)), 0)

            self.assertTrue(await delete_force_join_channel(session, perm.id))
            self.assertFalse(await delete_force_join_channel(session, perm.id))

    async def test_support_and_broadcast_models(self) -> None:
        factory = get_session_factory()
        async with factory() as session:
            session.add(SupportMessage(
                user_id=4001,
                user_message_id=10,
                owner_chat_id=7992889146,
                owner_message_id=99,
            ))
            session.add(BroadcastLog(
                sender_id=7992889146,
                target_rank="vip",
                total_recipients=5,
                sent_count=4,
                failed_count=1,
            ))
            await session.commit()
            self.assertIsNotNone(database._engine)


if __name__ == "__main__":
    unittest.main()
