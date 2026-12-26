import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.methods import DeleteMessage, EditMessageText, SendMessage

from app.handlers.ui import install_bot_typing_middleware


class FakeSession:
    def __init__(self):
        self.middlewares = []

    def middleware(self, fn):
        self.middlewares.append(fn)


class UITypingMiddlewareTests(unittest.IsolatedAsyncioTestCase):
    async def test_install_is_idempotent(self):
        bot = SimpleNamespace(session=FakeSession(), token="123:abc")
        install_bot_typing_middleware(bot)
        install_bot_typing_middleware(bot)
        self.assertEqual(len(bot.session.middlewares), 1)
        self.assertTrue(getattr(bot.session, "_typing_middleware_installed", False))

    async def test_send_message_dm_streams_preview_before_sending(self):
        bot = SimpleNamespace(session=FakeSession(), token="123:abc")
        install_bot_typing_middleware(bot)
        mw = bot.session.middlewares[0]
        calls = []

        async def make_request(req_bot, method):
            calls.append(type(method).__name__)
            return {"ok": True}

        with patch("app.handlers.ui.stream_draft_preview", new=AsyncMock(return_value=True)) as mock_stream:
            result = await mw(make_request, bot, SendMessage(chat_id=12345, text="Halo dunia, ini pesan uji!"))

        self.assertEqual(result, {"ok": True})
        mock_stream.assert_awaited_once()
        self.assertEqual(calls, ["SendMessage"])

    async def test_send_message_group_skips_draft_streaming(self):
        bot = SimpleNamespace(session=FakeSession(), token="123:abc")
        install_bot_typing_middleware(bot)
        mw = bot.session.middlewares[0]

        async def make_request(req_bot, method):
            return {"ok": True}

        with patch("app.handlers.ui.stream_draft_preview", new=AsyncMock(return_value=True)) as mock_stream:
            await mw(make_request, bot, SendMessage(chat_id=-100123456, text="Pesan grup panjang sekali"))

        mock_stream.assert_not_awaited()

    async def test_edit_message_text_dm_deletes_streams_and_resends(self):
        bot = SimpleNamespace(session=FakeSession(), token="123:abc")
        install_bot_typing_middleware(bot)
        mw = bot.session.middlewares[0]
        seen = []

        async def make_request(req_bot, method):
            seen.append(method)
            return {"sent": True}

        with patch("app.handlers.ui.stream_draft_preview", new=AsyncMock(return_value=True)) as mock_stream:
            result = await mw(
                make_request,
                bot,
                EditMessageText(chat_id=12345, message_id=99, text="<b>Menu baru</b> siap dipakai"),
            )

        self.assertEqual(result, {"sent": True})
        self.assertIsInstance(seen[0], DeleteMessage)
        self.assertEqual(seen[0].message_id, 99)
        self.assertIsInstance(seen[1], SendMessage)
        self.assertEqual(seen[1].text, "<b>Menu baru</b> siap dipakai")
        mock_stream.assert_awaited_once()

    async def test_edit_message_text_falls_back_on_send_failure(self):
        bot = SimpleNamespace(session=FakeSession(), token="123:abc")
        install_bot_typing_middleware(bot)
        mw = bot.session.middlewares[0]
        calls = []

        async def make_request(req_bot, method):
            calls.append(type(method).__name__)
            if isinstance(method, SendMessage):
                raise RuntimeError("send failed")
            return {"edited": True}

        with patch("app.handlers.ui.stream_draft_preview", new=AsyncMock(return_value=True)):
            result = await mw(
                make_request,
                bot,
                EditMessageText(chat_id=12345, message_id=99, text="Menu fallback panjang"),
            )

        self.assertEqual(result, {"edited": True})
        self.assertEqual(calls, ["DeleteMessage", "SendMessage", "EditMessageText"])


if __name__ == "__main__":
    unittest.main()
