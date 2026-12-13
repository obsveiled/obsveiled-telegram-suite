"""Single-host runtime for the private webhook adapter and MTProto listener.

Run this only on a persistent Python host with durable storage. Cloudflare Worker
remains the sole Telegram update ingress; this process must never poll Telegram.
"""
from __future__ import annotations

import asyncio
import logging
import os

import uvicorn

from app.database import close_database, init_database
# Register the persistent FSM table before the first metadata.create_all call.
import app.fsm_storage  # noqa: F401
from app.monitoring.worker import run_worker

logging.basicConfig(level=logging.INFO)


async def run_webhook(stop_event: asyncio.Event) -> None:
    config = uvicorn.Config(
        "app.webhook:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        log_level="info",
        proxy_headers=True,
    )
    server = uvicorn.Server(config)
    try:
        await server.serve()
    finally:
        stop_event.set()


async def monitor_supervisor(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        monitor_task = asyncio.create_task(
            run_worker(manage_database=False), name="board-mtproto-monitor"
        )
        stop_task = asyncio.create_task(stop_event.wait())
        done, _ = await asyncio.wait(
            {monitor_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if stop_task in done:
            monitor_task.cancel()
            await asyncio.gather(monitor_task, return_exceptions=True)
            return
        stop_task.cancel()
        await asyncio.gather(stop_task, return_exceptions=True)
        try:
            monitor_task.result()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logging.error(
                "MTProto monitor stopped (%s); retrying in 30 seconds.",
                type(exc).__name__,
            )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass


async def main() -> None:
    await init_database()
    stop_event = asyncio.Event()
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(run_webhook(stop_event), name="private-board-webhook")
            group.create_task(monitor_supervisor(stop_event), name="board-monitor-supervisor")
    finally:
        await close_database()


if __name__ == "__main__":
    asyncio.run(main())
