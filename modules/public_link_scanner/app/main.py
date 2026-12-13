import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from aiogram.types import Update

from app.config import get_settings
from app.bot.setup import create_bot, create_dispatcher

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("telegram_public_link_scanner")

bot = create_bot(settings.bot_token)
dispatcher = create_dispatcher()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await bot.set_webhook(
        url=settings.webhook_url,
        secret_token=settings.webhook_secret,
        allowed_updates=dispatcher.resolve_used_update_types(),
        drop_pending_updates=False,
    )
    logger.info("Telegram webhook configured.")
    yield
    try:
        await bot.delete_webhook(drop_pending_updates=False)
    finally:
        await bot.session.close()
    logger.info("Application shutdown complete.")


app = FastAPI(
    title="Telegram Public Link Scanner",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/")
async def root():
    return {
        "service": "Telegram Public Link Scanner",
        "status": "running",
        "stage": "project-foundation",
    }


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
):
    if x_telegram_bot_api_secret_token != settings.webhook_secret:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    try:
        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dispatcher.feed_update(bot, update)
    except Exception:
        logger.exception("Failed to process Telegram update")
        raise HTTPException(status_code=500, detail="Update processing failed")

    return {"ok": True}
