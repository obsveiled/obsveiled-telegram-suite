"""Encryption helpers for MTProto session strings.

Session strings are credentials. Keep plaintext only in process memory, never log
them, and never include them in user-facing messages or Owner dashboard output.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import MonitoringIdentity


def _fernet(key: str | bytes | None = None) -> Fernet:
    raw_key = key or get_settings().session_encryption_key
    if isinstance(raw_key, str):
        raw_key = raw_key.encode("ascii")
    if not raw_key:
        raise RuntimeError("SESSION_ENCRYPTION_KEY belum dikonfigurasi.")
    try:
        return Fernet(raw_key)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "SESSION_ENCRYPTION_KEY tidak valid. Gunakan key Fernet URL-safe 32-byte."
        ) from exc


def encrypt_session_string(session_string: str, key: str | bytes | None = None) -> str:
    if not session_string:
        raise ValueError("Session string tidak boleh kosong.")
    return _fernet(key).encrypt(session_string.encode("utf-8")).decode("ascii")


def decrypt_session_string(encrypted_value: str, key: str | bytes | None = None) -> str:
    try:
        return _fernet(key).decrypt(encrypted_value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Session tidak dapat dibuka; key salah atau data rusak.") from exc


async def save_monitoring_identity(
    session: AsyncSession,
    label: str,
    identity_type: str,
    session_string: str,
    owner_id: int | None = None,
    account_name: str | None = None,
    account_username: str | None = None,
    account_telegram_id: int | None = None,
) -> MonitoringIdentity:
    """Persist only an encrypted session string and non-secret metadata."""
    if identity_type not in {"system", "user"}:
        raise ValueError("Jenis monitoring identity harus system atau user.")
    if identity_type == "user" and owner_id is None:
        raise ValueError("Monitoring identity milik pengguna wajib memiliki owner_id.")
    cleaned_label = label.strip()[:96]
    if not cleaned_label:
        raise ValueError("Nama monitoring identity tidak boleh kosong.")
    runtime_label = "system" if identity_type == "system" else f"user:{owner_id}:{cleaned_label}"
    encrypted_value = encrypt_session_string(session_string)
    record = await session.scalar(
        select(MonitoringIdentity).where(MonitoringIdentity.label == runtime_label)
    )
    if record is None:
        record = MonitoringIdentity(
            owner_id=owner_id,
            label=runtime_label,
            identity_type=identity_type,
            account_name=account_name,
            account_username=account_username,
            account_telegram_id=account_telegram_id,
            encrypted_session=encrypted_value,
        )
        session.add(record)
    else:
        record.owner_id = owner_id
        record.identity_type = identity_type
        record.account_name = account_name
        record.account_username = account_username
        record.account_telegram_id = account_telegram_id
        record.encrypted_session = encrypted_value
        record.is_active = True
    await session.commit()
    await session.refresh(record)
    return record


async def load_monitoring_session(
    session: AsyncSession,
    identity_id: int,
    requesting_owner_id: int | None = None,
) -> str:
    """Decrypt a session for an authorized runtime caller; never log the result."""
    record = await session.get(MonitoringIdentity, identity_id)
    if record is None or not record.is_active:
        raise LookupError("Monitoring identity tidak ditemukan atau nonaktif.")
    if record.identity_type == "user" and record.owner_id != requesting_owner_id:
        raise PermissionError("Tidak berhak mengakses monitoring identity ini.")
    return decrypt_session_string(record.encrypted_session)
