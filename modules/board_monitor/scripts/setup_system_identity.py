"""Interactive one-time login for the system-owned Telegram monitoring account.

Run this from the deployment shell after setting API_ID, API_HASH, and
SESSION_ENCRYPTION_KEY. The resulting MTProto session is encrypted before storage.
"""
from __future__ import annotations

import asyncio
import getpass
import logging

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

from app.config import get_settings
from app.database import close_database, get_session_factory, init_database
from app.session_vault import save_monitoring_identity


async def setup_system_identity() -> None:
    settings = get_settings()
    if not settings.api_id or not settings.api_hash:
        raise RuntimeError("Isi API_ID dan API_HASH terlebih dahulu.")
    if not settings.session_encryption_key:
        raise RuntimeError("Isi SESSION_ENCRYPTION_KEY terlebih dahulu.")

    phone = input("Nomor Telegram akun monitoring (format internasional): ").strip()
    if not phone:
        raise ValueError("Nomor telepon wajib diisi.")

    client = TelegramClient(StringSession(), settings.api_id, settings.api_hash)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
        code = getpass.getpass("Kode login Telegram (input disembunyikan): ").strip()
        try:
            await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            password = getpass.getpass("Password verifikasi dua langkah (input disembunyikan): ")
            await client.sign_in(password=password)

        if not await client.is_user_authorized():
            raise RuntimeError("Login Telegram belum berhasil.")
        session_string = client.session.save()

        await init_database()
        factory = get_session_factory()
        async with factory() as session:
            record = await save_monitoring_identity(
                session=session,
                label="system",
                identity_type="system",
                session_string=session_string,
                owner_id=None,
            )
        print(f"Monitoring identity tersimpan terenkripsi (ID: {record.id}, label: system).")
        print("Session string tidak ditampilkan dan tidak disimpan sebagai file plaintext.")
    finally:
        await client.disconnect()
        await close_database()


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(setup_system_identity())


if __name__ == "__main__":
    main()
