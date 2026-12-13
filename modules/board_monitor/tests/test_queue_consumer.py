import asyncio
import unittest
from unittest.mock import patch

from app import queue_consumer


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status = status
        self.payload = payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json):
        self.calls.append((url, json))
        return self.responses.pop(0)


class QueueConsumerTests(unittest.IsolatedAsyncioTestCase):
    async def test_claim_dispatch_ack_flow(self):
        stop = asyncio.Event()
        item = {
            "key": "item:0000000000000001",
            "update": {"update_id": 77},
            "lease_token": "lease-token",
        }
        fake_session = FakeSession([
            FakeResponse(payload={"item": item}),
            FakeResponse(payload={"acked": True}),
        ])

        class SessionContext:
            async def __aenter__(self):
                return fake_session

            async def __aexit__(self, *args):
                return False

        with (
            patch.object(queue_consumer, "dispatch_update") as dispatch,
            patch.object(queue_consumer.aiohttp, "ClientSession", return_value=SessionContext()),
            patch.object(queue_consumer, "get_settings") as get_settings,
        ):
            async def stop_after_dispatch(payload):
                self.assertEqual(payload, {"update_id": 77})
                stop.set()
            dispatch.side_effect = stop_after_dispatch
            get_settings.return_value.board_monitor_queue_url = "https://queue.example.workers.dev"
            get_settings.return_value.board_monitor_queue_secret = "queue-secret"
            await queue_consumer.run_queue_consumer(stop)

        self.assertEqual(len(fake_session.calls), 2)
        self.assertTrue(fake_session.calls[0][0].endswith("/internal/queue/claim"))
        self.assertTrue(fake_session.calls[1][0].endswith("/internal/queue/ack"))


    async def test_dispatch_failure_does_not_acknowledge_queue_item(self):
        stop = asyncio.Event()
        item = {
            "key": "item:0000000000000002",
            "update": {"update_id": 78},
            "lease_token": "lease-token",
        }
        fake_session = FakeSession([FakeResponse(payload={"item": item})])

        class SessionContext:
            async def __aenter__(self):
                return fake_session

            async def __aexit__(self, *args):
                return False

        with (
            patch.object(queue_consumer, "dispatch_update") as dispatch,
            patch.object(queue_consumer.aiohttp, "ClientSession", return_value=SessionContext()),
            patch.object(queue_consumer, "get_settings") as get_settings,
        ):
            async def fail_dispatch(_payload):
                stop.set()
                raise RuntimeError("handler failed")
            dispatch.side_effect = fail_dispatch
            get_settings.return_value.board_monitor_queue_url = "https://queue.example.workers.dev"
            get_settings.return_value.board_monitor_queue_secret = "queue-secret"
            await queue_consumer.run_queue_consumer(stop)

        self.assertEqual(len(fake_session.calls), 1)
        self.assertTrue(fake_session.calls[0][0].endswith("/internal/queue/claim"))

    async def test_consumer_rejects_plain_http(self):
        with patch.object(queue_consumer, "get_settings") as get_settings:
            get_settings.return_value.board_monitor_queue_url = "http://queue.example"
            get_settings.return_value.board_monitor_queue_secret = "secret"
            with self.assertRaisesRegex(RuntimeError, "HTTPS"):
                await queue_consumer.run_queue_consumer(asyncio.Event())


if __name__ == "__main__":
    unittest.main()
