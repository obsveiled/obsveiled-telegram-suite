"""Async SQLAlchemy database setup and core persistence models."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import get_settings


class Base(DeclarativeBase):
    pass


class MessageTemplate(Base):
    """One editable message body per template key."""

    __tablename__ = "message_templates"
    __table_args__ = (UniqueConstraint("key", name="uq_message_templates_key"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class TelegramUser(Base):
    """Minimal Telegram profile and first-seen metadata."""

    __tablename__ = "telegram_users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    last_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    language_code: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PlanSetting(Base):
    """Owner-editable limits and feature permissions for a subscription plan."""

    __tablename__ = "plan_settings"

    plan_name: Mapped[str] = mapped_column(String(16), primary_key=True)
    max_boards: Mapped[int] = mapped_column(Integer, nullable=False)
    max_keyword_sources: Mapped[int] = mapped_column(Integer, nullable=False)
    max_keywords: Mapped[int] = mapped_column(Integer, nullable=False)
    allow_dm: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allow_groups: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_channels: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    daily_digest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    keyword_alert: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    request_board: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class VIPSubscription(Base):
    """VIP entitlement; a null expiry means permanent VIP."""

    __tablename__ = "vip_subscriptions"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class VIPGrantEvent(Base):
    """Idempotency record for one Owner /owner_vip Telegram message."""

    __tablename__ = "vip_grant_events"
    __table_args__ = (
        UniqueConstraint("chat_id", "message_id", name="uq_vip_grant_telegram_message"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class RequestBoard(Base):
    """One user's monitored MasterPoll message and its latest observed snapshot."""

    __tablename__ = "request_boards"
    __table_args__ = (
        UniqueConstraint("owner_id", "chat_id", "message_id", name="uq_request_board_owner_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    chat_username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    monitoring_identity: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_snapshot_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    last_snapshot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_gap_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    daily_recap_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    daily_recap_time: Mapped[str] = mapped_column(String(5), default="21:00", nullable=False)
    daily_recap_last_sent: Mapped[str | None] = mapped_column(String(10), nullable=True)
    weekly_recap_last_sent: Mapped[str | None] = mapped_column(String(10), nullable=True)
    monthly_recap_last_sent: Mapped[str | None] = mapped_column(String(7), nullable=True)
    chat_reset_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chat_reset_cutoff: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class RequestEntry(Base):
    """An immutable anonymous request entry archived from a board snapshot."""

    __tablename__ = "request_entries"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    board_id: Mapped[int] = mapped_column(ForeignKey("request_boards.id", ondelete="CASCADE"), index=True)
    entry_text: Mapped[str] = mapped_column(Text, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    source_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    continuity_confirmed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KeywordSource(Base):
    """A Telegram chat monitored for one user's Keyword Alert rules."""

    __tablename__ = "keyword_sources"
    __table_args__ = (
        UniqueConstraint("owner_id", "chat_id", name="uq_keyword_source_owner_chat"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    chat_title: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    chat_username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    monitoring_identity: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class KeywordRule(Base):
    """One case-insensitive keyword configured by a user."""

    __tablename__ = "keyword_rules"
    __table_args__ = (
        UniqueConstraint("owner_id", "normalized_keyword", name="uq_keyword_rule_owner_term"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    keyword: Mapped[str] = mapped_column(String(256), nullable=False)
    normalized_keyword: Mapped[str] = mapped_column(String(256), nullable=False)
    match_mode: Mapped[str] = mapped_column(String(16), default="substring", nullable=False)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class KeywordRuleSource(Base):
    """Many-to-many mapping: a keyword can watch several sources."""

    __tablename__ = "keyword_rule_sources"

    rule_id: Mapped[int] = mapped_column(
        ForeignKey("keyword_rules.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("keyword_sources.id", ondelete="CASCADE"), primary_key=True
    )


class KeywordAlertDelivery(Base):
    """Idempotency record for a delivered alert for a source message."""

    __tablename__ = "keyword_alert_deliveries"
    __table_args__ = (
        UniqueConstraint("rule_id", "chat_id", "message_id", name="uq_keyword_alert_message"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("keyword_rules.id", ondelete="CASCADE"))
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class MonitoringIdentity(Base):
    """Encrypted MTProto session reference for system or seller monitoring accounts."""

    __tablename__ = "monitoring_identities"
    __table_args__ = (UniqueConstraint("label", name="uq_monitoring_identity_label"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    identity_type: Mapped[str] = mapped_column(String(16), nullable=False)
    account_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    account_username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    account_telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    encrypted_session: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class WorkerHeartbeat(Base):
    """Latest health heartbeat from the long-running MTProto worker."""

    __tablename__ = "worker_heartbeats"

    worker_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    active_identity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(String(128), nullable=True)


class UserNotificationPreference(Base):
    """Stores whether a user wants alerts in DM, groups/channels, or both."""

    __tablename__ = "user_notification_prefs"

    owner_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    delivery_mode: Mapped[str] = mapped_column(String(16), default="dm_only", nullable=False)
    board_delivery_mode: Mapped[str] = mapped_column(String(16), default="dm_only", nullable=False)
    wtb_delivery_mode: Mapped[str] = mapped_column(String(16), default="dm_only", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class BoardNotificationRoute(Base):
    """Per-board custom notification routing (DM and/or specific groups/channels)."""

    __tablename__ = "board_notification_routes"
    __table_args__ = (
        UniqueConstraint("board_id", "target_type", "destination_id", name="uq_board_notif_route"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    board_id: Mapped[int] = mapped_column(
        ForeignKey("request_boards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)  # "dm" | "destination"
    destination_id: Mapped[int | None] = mapped_column(
        ForeignKey("notification_destinations.id", ondelete="CASCADE"), nullable=True
    )


class NotificationDestination(Base):
    """A user's selected group or channel for VIP notification delivery."""

    __tablename__ = "notification_destinations"
    __table_args__ = (
        UniqueConstraint("owner_id", "chat_id", "module", name="uq_notification_destination_owner_chat_mod"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_title: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    destination_type: Mapped[str] = mapped_column(String(16), nullable=False)
    module: Mapped[str] = mapped_column(String(32), default="all", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class DailyDigestLog(Base):
    """Idempotency record for one user's daily digest."""

    __tablename__ = "daily_digest_logs"
    __table_args__ = (
        UniqueConstraint("owner_id", "digest_date", name="uq_daily_digest_user_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    digest_date: Mapped[str] = mapped_column(String(10), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class PendingSessionTransfer(Base):
    """One-time, short-lived authorization for an encrypted seller session import."""

    __tablename__ = "pending_session_transfers"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_pending_session_transfer_hash"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



class UserRole(Base):
    """Persistent elevated role assignments (currently 'admin'); Owner stays in env."""

    __tablename__ = "user_roles"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    granted_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class ForceJoinChannel(Base):
    """Channel/group users must join before using the bot; null expiry means permanent."""

    __tablename__ = "force_join_channels"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    chat_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    invite_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    added_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class SupportMessage(Base):
    """Maps a message forwarded to an Owner chat back to the originating user."""

    __tablename__ = "support_messages"
    __table_args__ = (
        UniqueConstraint("owner_chat_id", "owner_message_id", name="uq_support_owner_msg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    owner_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    owner_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class BotGroup(Base):
    """Groups/supergroups where the bot has been observed, for Owner Broadcast."""
    __tablename__ = "bot_groups"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    chat_type: Mapped[str] = mapped_column(String(32), nullable=False, default="supergroup")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class BroadcastLog(Base):
    """Audit record for broadcasts sent by Owner or Admin."""

    __tablename__ = "broadcast_logs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sender_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    target_rank: Mapped[str] = mapped_column(String(16), nullable=False)
    total_recipients: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sent_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

_engine = None
_session_factory = None


def get_engine():
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        database_url = make_url(settings.database_url)
        if database_url.get_backend_name() == "sqlite" and database_url.database not in (None, "", ":memory:"):
            Path(database_url.database).expanduser().parent.mkdir(parents=True, exist_ok=True)
        if database_url.get_backend_name() == "sqlite":
            _engine = create_async_engine(
                settings.database_url,
                pool_pre_ping=True,
                connect_args={"timeout": 30},
            )

            @event.listens_for(_engine.sync_engine, "connect")
            def _configure_sqlite(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
                cursor.close()
        else:
            _engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    get_engine()
    return _session_factory


def _apply_sqlite_column_migrations(sync_connection) -> None:
    """Idempotently add newly introduced columns to existing SQLite tables."""
    if sync_connection.dialect.name != "sqlite":
        return
    migrations = {
        "request_boards": [
            ("chat_username", "VARCHAR(128)"),
            ("daily_recap_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
            ("daily_recap_time", "VARCHAR(5) NOT NULL DEFAULT '21:00'"),
            ("daily_recap_last_sent", "VARCHAR(10)"),
            ("weekly_recap_last_sent", "VARCHAR(10)"),
            ("monthly_recap_last_sent", "VARCHAR(7)"),
            ("chat_reset_days", "INTEGER"),
            ("chat_reset_cutoff", "DATETIME"),
        ],
        "request_entries": [
            ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
            ("deleted_at", "DATETIME"),
        ],
        "keyword_rules": [
            ("match_mode", "VARCHAR(16) NOT NULL DEFAULT 'substring'"),
            ("is_banned", "BOOLEAN NOT NULL DEFAULT 0"),
        ],
        "monitoring_identities": [
            ("account_name", "VARCHAR(256)"),
            ("account_username", "VARCHAR(128)"),
            ("account_telegram_id", "BIGINT"),
        ],
        "notification_destinations": [
            ("module", "VARCHAR(32) NOT NULL DEFAULT 'all'"),
        ],
        "user_notification_prefs": [
            ("board_delivery_mode", "VARCHAR(16) NOT NULL DEFAULT 'dm_only'"),
            ("wtb_delivery_mode", "VARCHAR(16) NOT NULL DEFAULT 'dm_only'"),
        ],
    }
    for table, columns in migrations.items():
        existing = {
            row[1]
            for row in sync_connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()
        }
        for col_name, col_def in columns:
            if col_name not in existing:
                sync_connection.exec_driver_sql(
                    f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"
                )


async def init_database() -> None:
    """Create missing tables and apply safe additive SQLite migrations."""
    engine = get_engine()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_apply_sqlite_column_migrations)


async def close_database() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
