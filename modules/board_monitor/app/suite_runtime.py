"""Single-host runtime for the private webhook adapter and MTProto listener.

Run this only on a persistent Python host with durable storage. Cloudflare Worker
remains the sole Telegram update ingress; this process must never poll Telegram.
"""
from __future__ import annotations

import asyncio
import logging
import os

import uvicorn

from app.monitoring.worker import run_worker

logging.basicConfig(level=logging.INFO)


async def run_webhook() -> None:
    config = uvicorn.Config(
        "app.webhook:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        log_level="info",
        proxy_headers=True,
    )
    server = uvicorn.Server(config)
    await server.serve()


async def run_monitor() -> None:
    while True:
        try:
            await run_worker(manage_database=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("MTProto monitor stopped; retrying in 30 seconds.")
        await asyncio.sleep(30)


async def main() -> None:
    async with asyncio.TaskGroup() as group:
        group.create_task(run_webhook(), name="private-board-webhook")
        group.create_task(run_monitor(), name="board-mtproto-monitor")


if __name__ == "__main__":
    asyncio.run(main())
