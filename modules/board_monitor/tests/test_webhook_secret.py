import unittest
from unittest.mock import patch

from app import webhook


class BoardMonitorDispatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_dispatcher_rejects_updates_before_startup(self):
        with (
            patch.object(webhook, "bot", None),
            patch.object(webhook, "dispatcher", None),
        ):
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                await webhook.dispatch_update({"update_id": 1})

    async def test_dispatch_update_validates_and_feeds_aiogram_update(self):
        class FakeBot:
            id = 123

        class FakeDispatcher:
            def __init__(self):
                self.calls = []

            async def feed_update(self, bot, update):
                self.calls.append((bot, update.update_id))

        fake_bot = FakeBot()
        fake_dispatcher = FakeDispatcher()
        with (
            patch.object(webhook, "bot", fake_bot),
            patch.object(webhook, "dispatcher", fake_dispatcher),
        ):
            await webhook.dispatch_update({
                "update_id": 42,
                "message": {
                    "message_id": 1,
                    "date": 1,
                    "chat": {"id": 123, "type": "private"},
                    "from": {"id": 123, "is_bot": False, "first_name": "Test"},
                    "text": "/start",
                },
            })
        self.assertEqual(fake_dispatcher.calls, [(fake_bot, 42)])

    async def test_startup_requires_https_queue_endpoint(self):
        with (
            patch.object(webhook, "bot", None),
            patch.object(webhook.settings, "bot_token", "test-token"),
            patch.object(webhook.settings, "board_monitor_queue_url", "http://insecure.test"),
            patch.object(webhook.settings, "board_monitor_queue_secret", "secret"),
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTPS"):
                await webhook.start_board_monitor()


if __name__ == "__main__":
    unittest.main()
