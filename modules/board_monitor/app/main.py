"""Board Monitor Telegram bot entry point."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramForbiddenError
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import func, select

from app.config import get_settings
from app.database import (
    DailyDigestLog, KeywordAlertDelivery, RequestBoard, RequestEntry, TelegramUser,
    VIPSubscription, close_database, init_database, get_session_factory
)
from app.handlers.owner_plans import router as owner_plans_router
from app.handlers.owner_dashboard import router as owner_dashboard_router
from app.handlers.destinations import router as destinations_router
from app.handlers.broadcast import router as broadcast_router
from app.handlers.force_join import router as force_join_router
from app.handlers.owner_ranks import router as owner_ranks_router
from app.handlers.owner_templates import router as owner_templates_router
from app.handlers.support import router as support_router
from app.handlers.keyword_alert import router as keyword_alert_router
from app.handlers.menu import router as menu_router
from app.handlers.monitoring_accounts import router as monitoring_accounts_router
from app.handlers.request_boards import router as request_boards_router
from app.handlers.recap import router as recap_router
from app.handlers.start import router as start_router
from app.handlers.ui import install_bot_typing_middleware
from app.middleware import ForceJoinMiddleware, UserActivityMiddleware
from app.plan_service import ensure_default_plans, get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message


async def vip_expiry_notifier(bot: Bot) -> None:
    """Downgrade is automatic; notify each expired VIP once using the editable template."""
    while True:
        now = datetime.now(timezone.utc)
        factory = get_session_factory()
        async with factory() as session:
            expired = list((await session.scalars(
                select(VIPSubscription).where(
                    VIPSubscription.expires_at.is_not(None),
                    VIPSubscription.expires_at <= now,
                    VIPSubscription.expired_notified_at.is_(None),
                )
            )).all())
            for subscription in expired:
                user = await session.get(TelegramUser, subscription.user_id)
                full_name = " ".join(part for part in (
                    user.first_name if user else "",
                    user.last_name if user else "",
                ) if part)
                text = await render_message(session, "vip_expired", {
                    "ID": subscription.user_id,
                    "NAME": user.first_name if user else "",
                    "SURNAME": user.last_name if user else "",
                    "NAMESURNAME": full_name,
                    "USERNAME": user.username if user and user.username else "",
                    "LANG": user.language_code if user else "",
                    "DATE": "",
                    "TIME": "",
                    "WEEKDAY": "",
                    "MENTION": "",
                    "GROUPNAME": "",
                    "PLAN": "Basic",
                })
                try:
                    await bot.send_message(subscription.user_id, text, parse_mode="HTML")
                except TelegramForbiddenError:
                    logging.info(
                        "VIP expiry notification skipped (user blocked/unreachable, user_id=%s)",
                        subscription.user_id,
                    )
                    subscription.expired_notified_at = now
                except Exception as exc:
                    logging.error(
                        "VIP expiry notification failed (user_id=%s): %s",
                        subscription.user_id, type(exc).__name__,
                    )
                else:
                    subscription.expired_notified_at = now
            if expired:
                await session.commit()
        await asyncio.sleep(60)


async def daily_digest_notifier(bot: Bot) -> None:
    """Send one editable daily activity summary per user after 09:00 local time."""
    settings = get_settings()
    zone = ZoneInfo(settings.timezone)
    while True:
        local_now = datetime.now(zone)
        if local_now.hour >= 9:
            local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            start_utc = local_start.astimezone(timezone.utc)
            end_utc = (local_start + timedelta(days=1)).astimezone(timezone.utc)
            digest_date = local_now.date().isoformat()
            factory = get_session_factory()
            async with factory() as session:
                users = list((await session.scalars(select(TelegramUser))).all())
                for user in users:
                    existing = await session.scalar(select(DailyDigestLog.id).where(
                        DailyDigestLog.owner_id == user.telegram_id,
                        DailyDigestLog.digest_date == digest_date,
                    ))
                    if existing is not None:
                        continue
                    plan_name = await get_effective_plan(session, user.telegram_id)
                    plan = await get_plan(session, plan_name)
                    if not plan.daily_digest or not plan.allow_dm:
                        continue
                    request_count = await session.scalar(
                        select(func.count()).select_from(RequestEntry)
                        .join(RequestBoard, RequestBoard.id == RequestEntry.board_id)
                        .where(
                            RequestBoard.owner_id == user.telegram_id,
                            RequestEntry.captured_at >= start_utc,
                            RequestEntry.captured_at < end_utc,
                        )
                    )
                    alert_count = await session.scalar(select(func.count()).select_from(
                        KeywordAlertDelivery
                    ).where(
                        KeywordAlertDelivery.owner_id == user.telegram_id,
                        KeywordAlertDelivery.delivered_at >= start_utc,
                        KeywordAlertDelivery.delivered_at < end_utc,
                    ))
                    full_name = " ".join(part for part in (user.first_name, user.last_name) if part)
                    text = await render_message(session, "daily_digest", {
                        "ID": user.telegram_id,
                        "NAME": user.first_name,
                        "SURNAME": user.last_name,
                        "NAMESURNAME": full_name,
                        "USERNAME": user.username or "",
                        "LANG": user.language_code,
                        "DATE": local_now.strftime("%d-%m-%Y"),
                        "TIME": local_now.strftime("%H:%M:%S"),
                        "WEEKDAY": local_now.strftime("%A"),
                        "MENTION": "",
                        "GROUPNAME": "",
                        "PLAN": plan_name.capitalize(),
                        "NEW_REQUEST_COUNT": request_count or 0,
                        "ALERT_COUNT": alert_count or 0,
                    })
                    try:
                        await bot.send_message(user.telegram_id, text, parse_mode="HTML")
                    except TelegramForbiddenError:
                        logging.info(
                            "Daily digest skipped for %s (user blocked/unreachable, user_id=%s)",
                            digest_date, user.telegram_id,
                        )
                    except Exception as exc:
                        logging.error(
                            "Daily digest delivery failed (user_id=%s): %s",
                            user.telegram_id, type(exc).__name__,
                        )
                        continue
                    session.add(DailyDigestLog(
                        owner_id=user.telegram_id,
                        digest_date=digest_date,
                        sent_at=datetime.now(timezone.utc),
                    ))
                    await session.commit()
        await asyncio.sleep(60)


async def main(manage_database: bool = True) -> None:
    settings = get_settings()
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN belum diatur pada environment.")

    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    if manage_database:
        await init_database()
    factory = get_session_factory()
    async with factory() as session:
        await ensure_default_templates(session)
        await ensure_default_plans(session)

    bot = Bot(token=settings.bot_token)
    install_bot_typing_middleware(bot)
    dispatcher = Dispatcher(storage=MemoryStorage())
    activity_middleware = UserActivityMiddleware()
    dispatcher.message.outer_middleware(activity_middleware)
    dispatcher.callback_query.outer_middleware(activity_middleware)
    force_join_middleware = ForceJoinMiddleware()
    dispatcher.message.outer_middleware(force_join_middleware)
    dispatcher.callback_query.outer_middleware(force_join_middleware)
    dispatcher.include_router(start_router)
    dispatcher.include_router(owner_templates_router)
    dispatcher.include_router(owner_plans_router)
    dispatcher.include_router(owner_dashboard_router)
    dispatcher.include_router(owner_ranks_router)
    dispatcher.include_router(broadcast_router)
    dispatcher.include_router(force_join_router)
    dispatcher.include_router(support_router)
    dispatcher.include_router(destinations_router)
    dispatcher.include_router(monitoring_accounts_router)
    dispatcher.include_router(request_boards_router)
    dispatcher.include_router(recap_router)
    dispatcher.include_router(keyword_alert_router)
    dispatcher.include_router(menu_router)

    expiry_task = asyncio.create_task(vip_expiry_notifier(bot))
    digest_task = asyncio.create_task(daily_digest_notifier(bot))
    try:
        await dispatcher.start_polling(bot)
    finally:
        expiry_task.cancel()
        digest_task.cancel()
        await asyncio.gather(expiry_task, digest_task, return_exceptions=True)
        await bot.session.close()
        if manage_database:
            await close_database()


if __name__ == "__main__":
    asyncio.run(main())
