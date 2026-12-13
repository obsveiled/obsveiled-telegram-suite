"""Authenticated HTTPS pull client for the Cloudflare Board Monitor queue."""
from __future__ import annotations

import asyncio
import logging

import aiohttp

from app.config import get_settings
from app.webhook import dispatch_update

logger = logging.getLogger("board_monitor.queue")


async def run_queue_consumer(stop_event: asyncio.Event) -> None:
    settings = get_settings()
    base_url = settings.board_monitor_queue_url.rstrip("/")
    secret = settings.board_monitor_queue_secret
    if not base_url.startswith("https://") or not secret:
        raise RuntimeError("A trusted HTTPS queue URL and BOARD_MONITOR_QUEUE_SECRET are required.")

    headers = {"x-suite-queue-secret": secret}
    timeout = aiohttp.ClientTimeout(total=35, connect=10)
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        while not stop_event.is_set():
            try:
                async with session.post(
                    f"{base_url}/internal/queue/claim",
                    json={"lease_seconds": 300},
                ) as response:
                    if response.status != 200:
                        raise RuntimeError(f"Queue claim returned HTTP {response.status}")
                    claim = await response.json()
                item = claim.get("item")
                if item is None:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=1.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                await dispatch_update(item["update"])
                async with session.post(
                    f"{base_url}/internal/queue/ack",
                    json={"key": item["key"], "lease_token": item["lease_token"]},
                ) as response:
                    if response.status != 200:
                        raise RuntimeError(f"Queue acknowledgement returned HTTP {response.status}")
                    acknowledgement = await response.json()
                if not acknowledgement.get("acked"):
                    raise RuntimeError("Queue lease expired before acknowledgement")
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, KeyError, ValueError) as exc:
                # Never log Telegram update bodies, queue tokens, or user messages.
                logger.error("Queue consumer cycle failed (%s); retrying.", type(exc).__name__)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
