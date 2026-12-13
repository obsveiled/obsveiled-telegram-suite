import os
import unittest
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "123:test-token")
os.environ.setdefault("TELEGRAM_API_ID", "12345")
os.environ.setdefault("TELEGRAM_API_HASH", "test-api-hash")
os.environ.setdefault("WORKER_INTERNAL_URL", "https://worker.test")
os.environ.setdefault("WORKER_INTERNAL_SECRET", "test-internal-secret")
os.environ.setdefault("REQUEST_ID", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
os.environ.setdefault("LOGIN_INPUT_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")

from app import scan_job


class FakeFloodWait(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


class ScanJobFloodWaitTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_floodwait_is_respected_before_one_retry(self):
        scan_job.CANCEL_EVENT.clear()
        with (
            patch.object(scan_job, "FloodWaitError", FakeFloodWait),
            patch.object(
                scan_job,
                "telegram_call",
                new=AsyncMock(side_effect=[FakeFloodWait(1), "completed"]),
            ) as telegram_call,
            patch.object(scan_job, "say") as say,
        ):
            result = await scan_job.telegram_call_with_floodwait(
                123, "test_stage", lambda: object()
            )

        self.assertEqual(result, "completed")
        self.assertEqual(telegram_call.await_count, 2)
        say.assert_called_once()

    async def test_long_floodwait_stops_without_retrying(self):
        with (
            patch.object(scan_job, "FloodWaitError", FakeFloodWait),
            patch.object(
                scan_job,
                "telegram_call",
                new=AsyncMock(side_effect=FakeFloodWait(901)),
            ) as telegram_call,
        ):
            with self.assertRaises(scan_job.UserFacingError):
                await scan_job.telegram_call_with_floodwait(
                    123, "test_stage", lambda: object()
                )

        self.assertEqual(telegram_call.await_count, 1)

    async def test_repeated_floodwait_stops_after_one_retry(self):
        scan_job.CANCEL_EVENT.clear()
        with (
            patch.object(scan_job, "FloodWaitError", FakeFloodWait),
            patch.object(
                scan_job,
                "telegram_call",
                new=AsyncMock(side_effect=[FakeFloodWait(1), FakeFloodWait(2)]),
            ) as telegram_call,
            patch.object(scan_job, "say"),
        ):
            with self.assertRaises(scan_job.UserFacingError):
                await scan_job.telegram_call_with_floodwait(
                    123, "test_stage", lambda: object()
                )

        self.assertEqual(telegram_call.await_count, 2)


if __name__ == "__main__":
    unittest.main()
