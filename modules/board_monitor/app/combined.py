"""Single-process entry point for hosts that provide one free app slot."""
from __future__ import annotations

import asyncio
import logging

from app.database import close_database, init_database
from app.main import main as run_bot
from app.monitoring.worker import run_worker


async def bot_supervisor() -> None:
    """Restart polling if the bot process exits unexpectedly."""
    while True:
        try:
            await run_bot(manage_database=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Bot polling stopped; retrying in 10 seconds.")
        await asyncio.sleep(10)


async def worker_supervisor() -> None:
    """Keep the monitor alive and retry startup after recoverable failures."""
    while True:
        try:
            await run_worker(manage_database=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("MTProto worker stopped; retrying in 30 seconds.")
        await asyncio.sleep(30)


async def run_combined() -> None:
    await init_database()
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(bot_supervisor(), name="telegram-bot-supervisor")
            group.create_task(worker_supervisor(), name="mtproto-supervisor")
    finally:
        await close_database()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    asyncio.run(run_combined())


if __name__ == "__main__":
    main()
