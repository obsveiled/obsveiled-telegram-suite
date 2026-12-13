"""Private update adapter for the unified Cloudflare webhook.

Telegram updates arrive at the Cloudflare Worker first. This service never
registers a Telegram webhook and never polls updates; it only feeds validated
updates into the existing Board Monitor aiogram routers.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent, Update
from fastapi import FastAPI, Header, HTTPException, Request

from app.config import get_settings
from app.database import init_database, get_session_factory
from app.fsm_storage import PersistentFSMStorage
from app.template_service import render_message
from app.handlers.destinations import router as destinations_router
from app.handlers.keyword_alert import router as keyword_alert_router
from app.handlers.menu import router as menu_router
from app.handlers.monitoring_accounts import router as monitoring_accounts_router
from app.handlers.owner_dashboard import router as owner_dashboard_router
from app.handlers.owner_plans import router as owner_plans_router
from app.handlers.owner_templates import router as owner_templates_router
from app.handlers.request_boards import router as request_boards_router
from app.handlers.start import router as start_router
from app.main import daily_digest_notifier, vip_expiry_notifier
from app.middleware import UserActivityMiddleware
from app.plan_service import ensure_default_plans
from app.template_service import ensure_default_templates

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("board_monitor.webhook")

settings = get_settings()
bot: Bot | None = None
dispatcher: Dispatcher | None = None
background_tasks: list[asyncio.Task] = []


async def handle_dispatcher_error(event: ErrorEvent) -> bool:
    """Send the Owner-editable generic error text without logging update contents."""
    logger.error("Unhandled Board Monitor handler error: %s", type(event.exception).__name__)
    update = event.update
    message = update.message
    if message is None and update.callback_query is not None:
        message = update.callback_query.message
    if message is not None and message.chat.type == "private" and bot is not None:
        try:
            factory = get_session_factory()
            async with factory() as session:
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
    for router in (
        start_router,
        owner_templates_router,
        owner_plans_router,
        owner_dashboard_router,
        destinations_router,
        monitoring_accounts_router,
        request_boards_router,
        keyword_alert_router,
        menu_router,
    ):
        dp.include_router(router)
    dp.errors.register(handle_dispatcher_error)
    return dp


@asynccontextmanager
async def lifespan(_: FastAPI):
    global bot, dispatcher, background_tasks
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN must be configured for the unified bot.")
    if not settings.internal_secret:
        raise RuntimeError("BOARD_MONITOR_INTERNAL_SECRET must be configured.")

    await init_database()
    async with get_session_factory()() as session:
        await ensure_default_templates(session)
        await ensure_default_plans(session)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = build_dispatcher()
    background_tasks = [
        asyncio.create_task(vip_expiry_notifier(bot), name="vip-expiry-notifier"),
        asyncio.create_task(daily_digest_notifier(bot), name="daily-digest-notifier"),
    ]
    logger.info("Board Monitor private update adapter started; Telegram polling is disabled.")
    try:
        yield
    finally:
        for task in background_tasks:
            task.cancel()
        await asyncio.gather(*background_tasks, return_exceptions=True)
        if bot is not None:
            await bot.session.close()
        bot = None
        dispatcher = None
        background_tasks = []


app = FastAPI(
    title="Obsveiled Suite — Board Monitor Update Adapter",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    return {"ok": True, "service": "board-monitor-update-adapter"}


@app.post("/internal/telegram/update")
async def receive_update(
    request: Request,
    x_suite_internal_secret: str | None = Header(default=None),
):
    expected = settings.internal_secret
    if not expected or not x_suite_internal_secret or not hmac.compare_digest(
        x_suite_internal_secret, expected
    ):
        raise HTTPException(status_code=403, detail="Forbidden")
    if bot is None or dispatcher is None:
        raise HTTPException(status_code=503, detail="Adapter is not ready")

    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dispatcher.feed_update(bot, update)
    except HTTPException:
        raise
    except Exception as exc:
        # Avoid logging raw update payloads, encrypted transfer envelopes, or
        # request details that may contain user-provided sensitive content.
        logger.error("Board Monitor update processing failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Update processing failed") from None
    return {"ok": True}
