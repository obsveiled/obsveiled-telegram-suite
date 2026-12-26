"""Live MTProto event worker for Request Board and Keyword Alert modules."""
from __future__ import annotations

import asyncio
import html
import logging
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select
from telethon import TelegramClient, events
from telethon.errors import FloodWaitError, InviteRequestSentError, UserAlreadyParticipantError
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.sessions import StringSession

from app.config import get_settings
from app.handlers.ui import install_bot_typing_middleware
from app.database import (
    KeywordSource,
    MonitoringIdentity,
    BoardNotificationRoute,
    NotificationDestination,
    UserNotificationPreference,
    RequestBoard,
    TelegramUser,
    WorkerHeartbeat,
    get_session_factory,
    init_database,
    close_database,
)
from app.keyword_alert.service import (
    claim_alert_delivery,
    find_keyword_matches,
    has_delivered_message_for_owner,
    release_alert_delivery,
)
from app.request_board.archive_service import process_board_snapshot
from app.request_board.gsheet_sync import append_board_entries_to_gsheet
from app.request_board.parser import parse_masterpoll_entries
from app.session_vault import load_monitoring_session
from app.plan_service import get_effective_plan, get_plan
from app.template_service import ensure_default_templates, render_message

logger = logging.getLogger("board_monitor.worker")

# Telethon may dispatch overlapping edit handlers. Serialize snapshot diffs per board
# so two updates cannot read the same previous snapshot and archive duplicates.
_board_locks: dict[int, asyncio.Lock] = {}
_seed_retry_after: dict[int, float] = {}
_joined_chats: set[tuple[str, int]] = set()
_join_retry_after: dict[tuple[str, int], float] = {}


async def _write_worker_heartbeat(status: str, identity_count: int, error: str | None = None) -> None:
    factory = get_session_factory()
    async with factory() as session:
        record = await session.get(WorkerHeartbeat, "mtproto")
        if record is None:
            record = WorkerHeartbeat(
                worker_name="mtproto",
                status=status,
                active_identity_count=identity_count,
                last_seen_at=datetime.now(timezone.utc),
                last_error=error,
            )
            session.add(record)
        else:
            record.status = status
            record.active_identity_count = identity_count
            record.last_seen_at = datetime.now(timezone.utc)
            record.last_error = error
        await session.commit()


def _format_time(value: datetime, timezone_name: str) -> str:
    zone = ZoneInfo(timezone_name)
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(zone).strftime("%d-%m-%Y %H:%M:%S")


async def _deliver_user_notification(
    bot: Bot,
    session,
    owner_id: int,
    text: str,
    module: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    board_id: int | None = None,
) -> bool:
    """Deliver only to destinations permitted by the user's current plan."""
    plan_name = await get_effective_plan(session, owner_id)
    plan = await get_plan(session, plan_name)
    if module == "request_board" and not plan.request_board:
        return False
    if module == "keyword_alert" and not plan.keyword_alert:
        return False

    send_dm = False
    destinations: list[NotificationDestination] = []

    custom_routes: list[BoardNotificationRoute] = []
    if module == "request_board" and board_id is not None:
        custom_routes = list((await session.scalars(
            select(BoardNotificationRoute).where(BoardNotificationRoute.board_id == board_id)
        )).all())

    if custom_routes:
        send_dm = any(r.target_type == "dm" for r in custom_routes)
        dest_ids = [r.destination_id for r in custom_routes if r.target_type == "destination" and r.destination_id is not None]
        if dest_ids:
            destinations = list((await session.scalars(
                select(NotificationDestination).where(
                    NotificationDestination.id.in_(dest_ids),
                    NotificationDestination.owner_id == owner_id,
                    NotificationDestination.is_active.is_(True),
                )
            )).all())
    elif module == "request_board":
        # Per-board routing rule: boards with no explicit destination ALWAYS default to DM only.
        # Ignore any legacy global 'both' row stored from older versions.
        send_dm = True
        destinations = []
    else:
        pref = await session.get(UserNotificationPreference, owner_id)
        if pref is None:
            delivery_mode = "dm_only"
        elif module == "keyword_alert":
            delivery_mode = pref.wtb_delivery_mode or pref.delivery_mode or "dm_only"
        else:
            delivery_mode = pref.delivery_mode or "dm_only"
        if delivery_mode not in {"both", "dm_only", "group_only"}:
            delivery_mode = "dm_only"
        send_dm = delivery_mode in {"both", "dm_only"}
        if delivery_mode in {"both", "group_only"}:
            destinations = list((await session.scalars(
                select(NotificationDestination).where(
                    NotificationDestination.owner_id == owner_id,
                    NotificationDestination.is_active.is_(True),
                    NotificationDestination.module.in_((module, "all")),
                )
            )).all())

    delivered = False
    if plan.allow_dm and send_dm:
        try:
            await bot.send_message(owner_id, text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
            delivered = True
        except Exception as exc:
            logger.error("DM notification failed (owner_id=%s): %s", owner_id, type(exc).__name__)
    for destination in destinations:
        permitted = (
            destination.destination_type == "group" and plan.allow_groups
        ) or (
            destination.destination_type == "channel" and plan.allow_channels
        )
        if not permitted:
            continue
        try:
            await bot.send_message(
                destination.chat_id,
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
            )
            delivered = True
        except Exception as exc:
            logger.error(
                "Group/channel notification failed (owner_id=%s, destination_id=%s): %s",
                owner_id, destination.id, type(exc).__name__,
            )
    return delivered


async def _message_url(event) -> str | None:
    try:
        chat = await event.get_chat()
        username = getattr(chat, "username", None)
    except Exception:
        username = None
    if username:
        return f"https://t.me/{username}/{event.message.id}"
    chat_id = event.chat_id
    if chat_id is None:
        return None
    raw_id = str(chat_id)
    internal_id = raw_id[4:] if raw_id.startswith("-100") else str(abs(chat_id))
    return f"https://t.me/c/{internal_id}/{event.message.id}"


async def _user_template_context(
    session,
    owner_id: int,
    event_time: datetime,
    plan_name: str,
) -> dict[str, object]:
    """Build safe, real Telegram profile/time placeholders for notifications."""
    user = await session.get(TelegramUser, owner_id)
    first_name = user.first_name if user else ""
    last_name = user.last_name if user else ""
    full_name = " ".join(part for part in (first_name, last_name) if part).strip()
    mention_label = full_name or (
        f"@{user.username}" if user and user.username else str(owner_id)
    )
    if event_time.tzinfo is None:
        event_time = event_time.replace(tzinfo=timezone.utc)
    local_time = event_time.astimezone(ZoneInfo(get_settings().timezone))
    mention = f'<a href="tg://user?id={owner_id}">{html.escape(mention_label)}</a>'
    return {
        "ID": owner_id,
        "NAME": first_name,
        "SURNAME": last_name,
        "NAMESURNAME": full_name or mention_label,
        "USERNAME": user.username if user and user.username else "",
        "LANG": user.language_code if user and user.language_code else "",
        "DATE": local_time.strftime("%d-%m-%Y"),
        "TIME": local_time.strftime("%H:%M:%S"),
        "WEEKDAY": local_time.strftime("%A"),
        "MENTION": mention,
        "GROUPNAME": "",
        "PLAN": plan_name.capitalize(),
    }


async def _allowed_request_board_ids(session) -> set[int]:
    """Return boards within each owner's current feature and active-board quota."""
    active_boards = list((await session.scalars(
        select(RequestBoard)
        .where(RequestBoard.is_active.is_(True))
        .order_by(RequestBoard.owner_id, RequestBoard.id)
    )).all())
    by_owner: dict[int, list[RequestBoard]] = {}
    for board in active_boards:
        by_owner.setdefault(board.owner_id, []).append(board)

    allowed: set[int] = set()
    for owner_id, owner_boards in by_owner.items():
        plan_name = await get_effective_plan(session, owner_id)
        plan = await get_plan(session, plan_name)
        if not plan.request_board or plan.max_boards <= 0:
            continue
        allowed.update(board.id for board in owner_boards[:plan.max_boards])
    return allowed


async def _handle_board_edit(bot: Bot, identity_label: str, event) -> None:
    if event.chat_id is None or event.message is None:
        return
    factory = get_session_factory()
    async with factory() as session:
        boards = list((await session.scalars(
            select(RequestBoard).where(
                RequestBoard.chat_id == event.chat_id,
                RequestBoard.message_id == event.message.id,
                RequestBoard.monitoring_identity == identity_label,
                RequestBoard.is_active.is_(True),
            )
        )).all())
        if not boards:
            return
        allowed_board_ids = await _allowed_request_board_ids(session)
        boards = [board for board in boards if board.id in allowed_board_ids]
        for board in boards:
            lock = _board_locks.setdefault(board.id, asyncio.Lock())
            async with lock:
                if board.last_snapshot_at is None:
                    baseline = parse_masterpoll_entries(event.message.message)
                    board.last_snapshot_json = json.dumps(baseline, ensure_ascii=False)
                    board.last_snapshot_at = event.message.edit_date or datetime.now(timezone.utc)
                    await session.commit()
                    logger.warning(
                        "Board baseline initialized on first edit; earlier changes may not be recoverable (board_id=%s)",
                        board.id,
                    )
                    continue
                result = await process_board_snapshot(
                    session,
                    board.id,
                    event.message.message,
                    event.message.id,
                    event.message.edit_date or datetime.now(timezone.utc),
                )
                if result.archived_count == 0 and not result.deleted_entries:
                    continue
                await ensure_default_templates(session)
                board_url = await _message_url(event)
                board_markup = InlineKeyboardMarkup(inline_keyboard=[[
                    *([InlineKeyboardButton(text="🔗 Buka Board", url=board_url)] if board_url else []),
                    InlineKeyboardButton(text="📚 Lihat Rekap", callback_data=f"grprekap:{board.id}:1"),
                ]])
                event_time = event.message.edit_date or datetime.now(timezone.utc)
                if result.new_entries:
                    asyncio.create_task(
                        append_board_entries_to_gsheet(
                            board.source_name, board.id, list(result.new_entries), observed_at=event_time
                        )
                    )
                for entry in result.new_entries:
                    plan_name = await get_effective_plan(session, board.owner_id)
                    context = await _user_template_context(
                        session, board.owner_id, event_time, plan_name
                    )
                    context.update({
                        "GROUPNAME": board.source_name or "",
                        "BOARD_NAME": board.source_name or str(board.message_id),
                        "REQUEST_TEXT": entry[:2400],
                        "EVENT_TIME": _format_time(event_time, get_settings().timezone),
                    })
                    text = await render_message(session, "board_new_request", context)
                    await _deliver_user_notification(
                        bot, session, board.owner_id, text, "request_board", board_markup, board_id=board.id
                    )
                for deleted_entry in result.deleted_entries:
                    del_text = (
                        f"🗑 <b>Request hilang dari board</b>\n"
                        f"Board: <b>{html.escape(board.source_name or 'Request Board')}</b>\n"
                        f"Waktu: {_format_time(event_time, get_settings().timezone)}\n\n"
                        f"<blockquote>{html.escape(deleted_entry[:2400])}</blockquote>\n\n"
                        "<i>Request tetap disimpan di arsip dengan label Hilang dari board.</i>"
                    )
                    await _deliver_user_notification(
                        bot, session, board.owner_id, del_text, "request_board", board_markup, board_id=board.id
                    )


async def _ensure_worker_joined(
    client: TelegramClient,
    identity_label: str,
    chat_id: int,
    chat_username: str | None,
) -> None:
    if not chat_username:
        return
    key = (identity_label, chat_id)
    if key in _joined_chats:
        return
    loop = asyncio.get_running_loop()
    if loop.time() < _join_retry_after.get(key, 0):
        return
    target = f"@{chat_username.lstrip('@')}"
    try:
        entity = await client.get_entity(target)
        await client(JoinChannelRequest(entity))
        _joined_chats.add(key)
        _join_retry_after.pop(key, None)
        logger.info("Auto-joined public chat %s for identity '%s'", target, identity_label)
    except UserAlreadyParticipantError:
        _joined_chats.add(key)
        _join_retry_after.pop(key, None)
    except InviteRequestSentError:
        _joined_chats.add(key)
    except FloodWaitError as exc:
        _join_retry_after[key] = loop.time() + max(60, exc.seconds)
    except Exception as exc:
        _join_retry_after[key] = loop.time() + 120
        logger.warning("Auto-join skipped for %s: %s", target, type(exc).__name__)


async def _auto_join_public_sources(client: TelegramClient, identity_label: str) -> None:
    factory = get_session_factory()
    async with factory() as session:
        sources = list((await session.scalars(
            select(KeywordSource).where(
                KeywordSource.monitoring_identity == identity_label,
                KeywordSource.is_active.is_(True),
            )
        )).all())
    for src in sources:
        if src.chat_username:
            await _ensure_worker_joined(client, identity_label, src.chat_id, src.chat_username)


async def _notify_board_changes(bot: Bot, session, board: RequestBoard, result, event_time: datetime) -> None:
    if result.archived_count == 0 and not result.deleted_entries:
        return
    await ensure_default_templates(session)
    if board.chat_username:
        board_url = f"https://t.me/{board.chat_username.lstrip('@')}/{board.message_id}"
    else:
        raw_id = str(board.chat_id)
        internal_id = raw_id[4:] if raw_id.startswith("-100") else str(abs(board.chat_id))
        board_url = f"https://t.me/c/{internal_id}/{board.message_id}"
    board_markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔗 Buka Board", url=board_url),
        InlineKeyboardButton(text="📚 Lihat Rekap", callback_data=f"grprekap:{board.id}:1"),
    ]])
    if result.new_entries:
        asyncio.create_task(
            append_board_entries_to_gsheet(
                board.source_name, board.id, list(result.new_entries), observed_at=event_time
            )
        )
    for entry in result.new_entries:
        plan_name = await get_effective_plan(session, board.owner_id)
        context = await _user_template_context(session, board.owner_id, event_time, plan_name)
        context.update({
            "GROUPNAME": board.source_name or "",
            "BOARD_NAME": board.source_name or str(board.message_id),
            "REQUEST_TEXT": entry[:2400],
            "EVENT_TIME": _format_time(event_time, get_settings().timezone),
        })
        text = await render_message(session, "board_new_request", context)
        await _deliver_user_notification(bot, session, board.owner_id, text, "request_board", board_markup, board_id=board.id)
    for deleted_entry in result.deleted_entries:
        del_text = (
            f"⚠️ <b>Request hilang dari board</b>\n"
            f"Board: <b>{html.escape(board.source_name or 'Request Board')}</b>\n"
            f"Waktu: {_format_time(event_time, get_settings().timezone)}\n\n"
            f"<blockquote>{html.escape(deleted_entry[:2400])}</blockquote>\n\n"
            "<i>Request tetap disimpan di arsip dengan label Hilang dari board.</i>"
        )
        await _deliver_user_notification(bot, session, board.owner_id, del_text, "request_board", board_markup, board_id=board.id)


async def _poll_board_snapshots(
    bot: Bot, client: TelegramClient, identity_label: str, only_unseeded: bool = False
) -> None:
    factory = get_session_factory()
    async with factory() as session:
        query = select(RequestBoard).where(
            RequestBoard.monitoring_identity == identity_label,
            RequestBoard.is_active.is_(True),
        )
        if only_unseeded:
            query = query.where(RequestBoard.last_snapshot_at.is_(None))
        boards = list((await session.scalars(query)).all())
        if not boards:
            return
        allowed_board_ids = await _allowed_request_board_ids(session)
        boards = [b for b in boards if b.id in allowed_board_ids]
        loop = asyncio.get_running_loop()
        for board in boards:
            if loop.time() < _seed_retry_after.get(board.id, 0):
                continue
            lock = _board_locks.setdefault(board.id, asyncio.Lock())
            async with lock:
                try:
                    if board.chat_username:
                        await _ensure_worker_joined(client, identity_label, board.chat_id, board.chat_username)
                    message = await client.get_messages(board.chat_id, ids=board.message_id)
                    if message is None:
                        _seed_retry_after[board.id] = loop.time() + 60
                        continue
                    event_time = message.edit_date or message.date or datetime.now(timezone.utc)
                    is_first_scan = (
                        board.last_snapshot_at is None
                        and (board.last_snapshot_json or "[]").strip() in {"", "[]"}
                    )
                    result = await process_board_snapshot(
                        session, board.id, message.message, message.id, event_time
                    )
                    _seed_retry_after.pop(board.id, None)
                    if is_first_scan:
                        board_url = (
                            f"https://t.me/{board.chat_username.lstrip('@')}/{board.message_id}"
                            if board.chat_username
                            else f"https://t.me/c/{str(board.chat_id)[4:] if str(board.chat_id).startswith('-100') else abs(board.chat_id)}/{board.message_id}"
                        )
                        markup = InlineKeyboardMarkup(inline_keyboard=[[
                            InlineKeyboardButton(text="🔗 Buka Board", url=board_url)
                        ]])
                        summary = (
                            f"✅ <b>Scan awal selesai!</b>\n"
                            f"Board: <b>{html.escape(board.source_name or 'Request Board')}</b>\n"
                            f"Total request tersimpan di arsip: <b>{result.total_visible_entries}</b>\n\n"
                            "<i>Notifikasi berikutnya dikirim hanya saat ada request baru di atas atau request hilang di tengah.</i>"
                        )
                        await _deliver_user_notification(bot, session, board.owner_id, summary, "request_board", markup, board_id=board.id)
                    elif result.archived_count > 0 or result.deleted_entries:
                        await _notify_board_changes(bot, session, board, result, event_time)
                except FloodWaitError as exc:
                    await session.rollback()
                    _seed_retry_after[board.id] = loop.time() + max(30, exc.seconds)
                except Exception:
                    await session.rollback()
                    _seed_retry_after[board.id] = loop.time() + 60
                    logger.exception("Could not poll board_id=%s", board.id)


async def _seed_loop(bot: Bot, client: TelegramClient, identity_label: str) -> None:
    last_full_poll = 0.0
    loop = asyncio.get_running_loop()
    while True:
        now = loop.time()
        do_full = (now - last_full_poll) >= 30.0
        await _auto_join_public_sources(client, identity_label)
        await _poll_board_snapshots(bot, client, identity_label, only_unseeded=not do_full)
        if do_full:
            last_full_poll = now
        await asyncio.sleep(5)


async def _handle_new_message(bot: Bot, identity_label: str, event) -> None:
    if event.chat_id is None or event.message is None:
        return
    message_text = event.message.message or ""
    if not message_text:
        return
    chat_fetched = False
    live_username = None
    try:
        chat = await event.get_chat()
        if chat is not None:
            chat_fetched = True
            live_username = getattr(chat, "username", None)
            if not live_username:
                # Channels with collectible/multiple usernames store them in `chat.usernames`.
                usernames = getattr(chat, "usernames", None) or []
                for u in usernames:
                    if getattr(u, "active", True) and getattr(u, "username", None):
                        live_username = u.username
                        break
    except Exception:
        chat_fetched = False
    factory = get_session_factory()
    async with factory() as session:
        # Public-only enforcement: only pause if get_chat() SUCCEEDED and confirmed
        # the channel truly has no active public username (never pause on transient errors).
        active_sources = list((await session.scalars(
            select(KeywordSource).where(
                KeywordSource.chat_id == event.chat_id,
                KeywordSource.monitoring_identity == identity_label,
                KeywordSource.is_active.is_(True),
            )
        )).all())
        if chat_fetched and active_sources and not live_username:
            for src in active_sources:
                if src.chat_username:
                    fresh = await session.get(KeywordSource, src.id)
                    if fresh is None or not fresh.is_active:
                        continue
                    fresh.is_active = False
                    await session.commit()
                    await _deliver_user_notification(
                        bot,
                        session,
                        src.owner_id,
                        (
                            f"⚠️ <b>Scan WTB dijeda</b>\n"
                            f"Sumber <b>{html.escape(src.chat_title)}</b> berubah menjadi privat "
                            f"(username publik tidak lagi tersedia).\n"
                            f"Scan WTB hanya mendukung grup/channel publik."
                        ),
                        "keyword_alert",
                    )
            return

        matches = await find_keyword_matches(
            session, event.chat_id, message_text, monitoring_identity=identity_label
        )
        if not matches:
            return
        await ensure_default_templates(session)
        url = await _message_url(event)
        keyboard = (
            InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🔎 Lihat pesan asli", url=url)
            ]])
            if url else None
        )
        message_time = _format_time(event.message.date, get_settings().timezone)

        # Strictly 1 chat = 1 notification per owner even if multiple keywords match.
        by_owner: dict[int, list] = {}
        for match in matches:
            by_owner.setdefault(match.owner_id, []).append(match)

        for owner_id, owner_matches in by_owner.items():
            if await has_delivered_message_for_owner(
                session, owner_id, event.chat_id, event.message.id
            ):
                continue
            primary = owner_matches[0]
            plan_name = await get_effective_plan(session, owner_id)
            claimed = await claim_alert_delivery(
                session, primary, event.chat_id, event.message.id
            )
            if not claimed:
                continue
            combined_keywords = ", ".join(dict.fromkeys(m.keyword for m in owner_matches))
            try:
                context = await _user_template_context(
                    session, owner_id, event.message.date, plan_name
                )
                context.update({
                    "GROUPNAME": primary.source_title,
                    "KEYWORD": combined_keywords,
                    "SOURCE_NAME": primary.source_title,
                    "MESSAGE_TIME": message_time,
                    "MESSAGE_TEXT": message_text[:2400],
                })
                text = await render_message(session, "keyword_alert", context)
                delivered = await _deliver_user_notification(
                    bot, session, owner_id, text, "keyword_alert", keyboard
                )
                if not delivered:
                    await release_alert_delivery(
                        session, primary, event.chat_id, event.message.id
                    )
            except Exception as exc:
                await release_alert_delivery(
                    session, primary, event.chat_id, event.message.id
                )
                logger.error(
                    "Keyword alert delivery failed (owner_id=%s, rule_id=%s): %s",
                    owner_id,
                    primary.rule_id,
                    type(exc).__name__,
                )


async def run_worker(manage_database: bool = True) -> None:
    """Maintain a live client for every active system or seller monitoring identity."""
    settings = get_settings()
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN belum diatur.")
    if not settings.api_id or not settings.api_hash:
        raise RuntimeError("API_ID dan API_HASH belum diatur.")

    if manage_database:
        await init_database()
    bot = Bot(token=settings.bot_token)
    install_bot_typing_middleware(bot)
    factory = get_session_factory()
    clients: dict[int, TelegramClient] = {}
    run_tasks: dict[int, asyncio.Task] = {}
    seed_tasks: dict[int, asyncio.Task] = {}
    retry_after: dict[int, float] = {}
    last_heartbeat = 0.0
    loop = asyncio.get_running_loop()

    async def stop_identity(identity_id: int) -> None:
        client = clients.pop(identity_id, None)
        seed_task = seed_tasks.pop(identity_id, None)
        run_task = run_tasks.pop(identity_id, None)
        if seed_task is not None:
            seed_task.cancel()
            await asyncio.gather(seed_task, return_exceptions=True)
        if client is not None:
            await client.disconnect()
        if run_task is not None:
            if not run_task.done():
                run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)

    async def start_identity(identity_id: int, label: str, owner_id: int | None) -> None:
        async with factory() as session:
            session_string = await load_monitoring_session(
                session, identity_id, requesting_owner_id=owner_id
            )
        client = TelegramClient(
            StringSession(session_string), settings.api_id, settings.api_hash
        )
        try:
            await client.connect()
            if not await client.is_user_authorized():
                raise RuntimeError(f"Monitoring identity '{label}' belum terotorisasi.")

            client.add_event_handler(
                lambda event, b=bot, identity=label: _handle_new_message(b, identity, event),
                events.NewMessage(incoming=True),
            )
            client.add_event_handler(
                lambda event, b=bot, identity=label: _handle_board_edit(b, identity, event),
                events.MessageEdited(),
            )
        except Exception:
            await client.disconnect()
            raise
        clients[identity_id] = client
        # One task performs the initial baseline and then periodic discovery; no duplicate seeding.
        seed_tasks[identity_id] = asyncio.create_task(_seed_loop(bot, client, label))
        run_tasks[identity_id] = asyncio.create_task(client.run_until_disconnected())
        logger.info("Monitoring identity '%s' connected.", label)

    try:
        while True:
            async with factory() as session:
                identities = list((await session.scalars(
                    select(MonitoringIdentity).where(MonitoringIdentity.is_active.is_(True))
                )).all())
                identity_data = [(item.id, item.label, item.owner_id) for item in identities]
            active_ids = {item[0] for item in identity_data}

            # Stop clients whose identity was disabled or removed.
            for identity_id in list(clients):
                if identity_id not in active_ids:
                    logger.info("Monitoring identity id=%s was disabled; disconnecting.", identity_id)
                    await stop_identity(identity_id)
                    retry_after.pop(identity_id, None)

            # Detect disconnected clients and retry with a backoff.
            for identity_id, task in list(run_tasks.items()):
                if task.done():
                    retry_delay = 30
                    try:
                        task.result()
                        logger.warning("Monitoring identity id=%s disconnected.", identity_id)
                    except asyncio.CancelledError:
                        pass
                    except FloodWaitError as exc:
                        retry_delay = max(30, exc.seconds)
                        logger.warning(
                            "FloodWait after disconnect for identity id=%s; retrying after %s seconds.",
                            identity_id, exc.seconds,
                        )
                    except Exception as exc:
                        retry_delay = 60
                        logger.error(
                            "Monitoring identity id=%s stopped unexpectedly: %s",
                            identity_id, type(exc).__name__,
                        )
                    await stop_identity(identity_id)
                    retry_after[identity_id] = loop.time() + retry_delay

            # Connect identities added while the worker is already running.
            for identity_id, label, owner_id in identity_data:
                if identity_id in clients or loop.time() < retry_after.get(identity_id, 0):
                    continue
                try:
                    await start_identity(identity_id, label, owner_id)
                    retry_after.pop(identity_id, None)
                except FloodWaitError as exc:
                    retry_after[identity_id] = loop.time() + max(30, exc.seconds)
                    logger.warning(
                        "FloodWait while connecting identity '%s'; retrying after %s seconds.",
                        label, exc.seconds,
                    )
                except Exception:
                    retry_after[identity_id] = loop.time() + 60
                    logger.exception("Could not connect monitoring identity '%s'.", label)

            # Keep baseline discovery alive if a transient database issue stopped its task.
            for identity_id, task in list(seed_tasks.items()):
                if task.done() and identity_id in clients:
                    try:
                        task.result()
                    except asyncio.CancelledError:
                        pass
                    except Exception:
                        logger.exception("Board baseline task failed for identity id=%s.", identity_id)
                    client = clients[identity_id]
                    label = next((item[1] for item in identity_data if item[0] == identity_id), None)
                    if label:
                        seed_tasks[identity_id] = asyncio.create_task(_seed_loop(bot, client, label))

            if loop.time() - last_heartbeat >= 30:
                status = "online" if clients else "offline"
                error = None if clients else "no_active_identity"
                await _write_worker_heartbeat(status, len(clients), error)
                last_heartbeat = loop.time()

            await asyncio.sleep(10)
    except Exception as exc:
        await _write_worker_heartbeat("error", len(clients), type(exc).__name__)
        raise
    finally:
        for identity_id in list(clients):
            await stop_identity(identity_id)
        await _write_worker_heartbeat("offline", 0)
        await bot.session.close()
        if manage_database:
            await close_database()


def main() -> None:
    logging.basicConfig(
        level=getattr(logging, get_settings().log_level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
