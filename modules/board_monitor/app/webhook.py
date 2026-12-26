"""Board Monitor bot lifecycle and Telegram update dispatcher.

The service receives updates only by pulling them from the authenticated
Cloudflare Durable Object queue. It does not expose a public HTTP endpoint
and never registers or polls Telegram's Bot API webhook.
"""
from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import ErrorEvent, Update

from app.config import get_settings
from app.database import get_session_factory
from app.handlers.ui import install_bot_typing_middleware
from app.fsm_storage import PersistentFSMStorage
from app.template_service import render_message
from app.handlers.destinations import router as destinations_router
from app.handlers.keyword_alert import router as keyword_alert_router
from app.handlers.menu import router as menu_router
from app.handlers.monitoring_accounts import router as monitoring_accounts_router
from app.handlers.owner_dashboard import router as owner_dashboard_router
from app.handlers.owner_plans import router as owner_plans_router
from app.handlers.broadcast import router as broadcast_router
from app.handlers.force_join import router as force_join_router
from app.handlers.owner_ranks import router as owner_ranks_router
from app.handlers.owner_templates import router as owner_templates_router
from app.handlers.support import router as support_router
from app.handlers.request_boards import router as request_boards_router
from app.handlers.recap import router as recap_router
from app.handlers.start import router as start_router
from app.main import daily_digest_notifier, vip_expiry_notifier
from app.request_board.recap_scheduler import board_recap_scheduler
from app.middleware import ForceJoinMiddleware, UserActivityMiddleware
from app.plan_service import ensure_default_plans
from app.template_service import ensure_default_templates

logger = logging.getLogger("board_monitor.dispatcher")
settings = get_settings()
bot: Bot | None = None
dispatcher: Dispatcher | None = None
background_tasks: list[asyncio.Task] = []
_dispatch_failed: ContextVar[bool] = ContextVar("board_dispatch_failed", default=False)


async def handle_dispatcher_error(event: ErrorEvent) -> bool:
    """Handle expired callback queries without retrying an update that can never succeed."""
    if isinstance(event.exception, TelegramBadRequest):
        error_text = str(event.exception).lower()
        if "query is too old" in error_text or "query id is invalid" in error_text:
            logger.warning("Ignoring expired Telegram callback query; the update cannot be retried.")
            return True

    _dispatch_failed.set(True)
    logger.error(
        "Unhandled Board Monitor handler error (%s)",
        type(event.exception).__name__,
        exc_info=(type(event.exception), event.exception, event.exception.__traceback__),
    )
    update = event.update
    message = update.message
    if message is None and update.callback_query is not None:
        message = update.callback_query.message
    if message is not None and message.chat.type == "private" and bot is not None:
        try:
            async with get_session_factory()() as session:
                text = await render_message(session, "generic_error", {})
            await bot.send_message(message.chat.id, text, parse_mode=ParseMode.HTML)
        except Exception as exc:
            logger.error("Generic error notice failed: %s", type(exc).__name__)
    return True


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=PersistentFSMStorage())
    activity = UserActivityMiddleware()
    dp.message.outer_middleware(activity)
    dp.callback_query.outer_middleware(activity)
    force_join = ForceJoinMiddleware()
    dp.message.outer_middleware(force_join)
    dp.callback_query.outer_middleware(force_join)
    for router in (
        start_router,
        owner_templates_router,
        owner_plans_router,
        owner_dashboard_router,
        owner_ranks_router,
        broadcast_router,
        force_join_router,
        support_router,
        destinations_router,
        monitoring_accounts_router,
        request_boards_router,
        recap_router,
        keyword_alert_router,
        menu_router,
    ):
        dp.include_router(router)
    dp.errors.register(handle_dispatcher_error)
    return dp


async def start_board_monitor() -> None:
    global bot, dispatcher, background_tasks
    if bot is not None:
        return
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN must be configured for the unified bot.")
    if not settings.board_monitor_queue_url.startswith("https://"):
        raise RuntimeError("BOARD_MONITOR_QUEUE_URL must be an HTTPS Cloudflare Worker URL.")
    if not settings.board_monitor_queue_secret:
        raise RuntimeError("BOARD_MONITOR_QUEUE_SECRET must be configured.")

    async with get_session_factory()() as session:
        await ensure_default_templates(session)
        await ensure_default_plans(session)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    install_bot_typing_middleware(bot)
    dispatcher = build_dispatcher()
    background_tasks = [
        asyncio.create_task(vip_expiry_notifier(bot), name="vip-expiry-notifier"),
        asyncio.create_task(daily_digest_notifier(bot), name="daily-digest-notifier"),
        asyncio.create_task(board_recap_scheduler(bot), name="board-recap-scheduler"),
    ]
    logger.info("Board Monitor dispatcher ready; updates are pulled over HTTPS.")


async def dispatch_update(payload: dict) -> None:
    if bot is None or dispatcher is None:
        raise RuntimeError("Board Monitor dispatcher is not ready.")
    update = Update.model_validate(payload, context={"bot": bot})
    token = _dispatch_failed.set(False)
    try:
        await dispatcher.feed_update(bot, update)
        if _dispatch_failed.get():
            raise RuntimeError("A Board Monitor handler failed; queue item must be retried.")
    finally:
        _dispatch_failed.reset(token)


async def stop_board_monitor() -> None:
    global bot, dispatcher, background_tasks
    for task in background_tasks:
        task.cancel()
    await asyncio.gather(*background_tasks, return_exceptions=True)
    background_tasks = []
    if bot is not None:
        await bot.session.close()
    bot = None
    dispatcher = None
