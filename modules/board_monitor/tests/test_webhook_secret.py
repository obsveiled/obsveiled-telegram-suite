import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from app import webhook


class WebhookSecretTests(unittest.IsolatedAsyncioTestCase):
    async def test_internal_adapter_rejects_missing_or_wrong_secret(self):
        with patch.object(webhook.settings, "internal_secret", "expected-secret"):
            with self.assertRaises(HTTPException) as missing:
                await webhook.receive_update(request=None, x_suite_internal_secret=None)
            self.assertEqual(missing.exception.status_code, 403)

            with self.assertRaises(HTTPException) as wrong:
                await webhook.receive_update(request=None, x_suite_internal_secret="wrong")
            self.assertEqual(wrong.exception.status_code, 403)

            # A correct secret passes authentication and reaches readiness validation.
            with self.assertRaises(HTTPException) as accepted:
                await webhook.receive_update(
                    request=None, x_suite_internal_secret="expected-secret"
                )
            self.assertEqual(accepted.exception.status_code, 503)

    async def test_unhandled_private_update_uses_editable_generic_error_template(self):
        class FakeBot:
            def __init__(self):
                self.calls = []

            async def send_message(self, chat_id, text, **kwargs):
                self.calls.append((chat_id, text))

        class FakeSessionContext:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *args):
                return False

        fake_bot = FakeBot()
        fake_message = SimpleNamespace(
            chat=SimpleNamespace(type="private", id=321)
        )
        fake_update = SimpleNamespace(message=fake_message, callback_query=None)
        fake_event = SimpleNamespace(
            exception=RuntimeError("sensitive internal detail"),
            update=fake_update,
        )
        with (
            patch.object(webhook, "bot", fake_bot),
            patch.object(webhook, "get_session_factory", return_value=lambda: FakeSessionContext()),
            patch.object(webhook, "render_message", new=AsyncMock(return_value="Custom safe error")),
        ):
            handled = await webhook.handle_dispatcher_error(fake_event)

        self.assertTrue(handled)
        self.assertEqual(fake_bot.calls, [(321, "Custom safe error")])


if __name__ == "__main__":
    unittest.main()
