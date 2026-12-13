"""User-owned MTProto account connection via encrypted local login transfer."""
from __future__ import annotations

import hashlib
import html
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message
from sqlalchemy import delete, select, update
from telethon.sessions import StringSession

from app.database import (
    MonitoringIdentity,
    PendingSessionTransfer,
    get_session_factory,
)
from app.session_transfer import decrypt_session_transfer, export_transfer_public_key
from app.session_vault import encrypt_session_string, save_monitoring_identity

router = Router(name="monitoring_accounts")


@router.message(Command("connect_telegram"))
async def begin_personal_connection(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    if message.chat.type != "private":
        await message.answer("Demi keamanan, hubungkan akun Telegram melalui chat pribadi bot.")
        return
    try:
        public_key = export_transfer_public_key()
        # Fail early if the at-rest encryption key is missing or malformed.
        encrypt_session_string("configuration-check")
    except RuntimeError:
        await message.answer(
            "⚠️ Koneksi akun pribadi belum disiapkan dengan lengkap oleh Owner. "
            "Silakan coba lagi nanti."
        )
        return

    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(delete(PendingSessionTransfer).where(
            PendingSessionTransfer.owner_id == user.id,
            PendingSessionTransfer.consumed_at.is_(None),
        ))
        session.add(PendingSessionTransfer(
            owner_id=user.id,
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            created_at=now,
            expires_at=now + timedelta(minutes=20),
        ))
        await session.commit()

    script_path = Path(__file__).resolve().parents[2] / "scripts" / "connect_user_identity.py"
    if not script_path.is_file():
        await message.answer("⚠️ Skrip koneksi tidak ditemukan di server. Hubungi Owner.")
        return

    await message.answer_document(
        BufferedInputFile(public_key, filename="board_monitor_server_public.pem"),
        caption="🔐 Kunci publik Board Monitor. File ini aman dibagikan ke skrip koneksi lokal.",
    )
    await message.answer_document(
        BufferedInputFile(script_path.read_bytes(), filename="connect_user_identity.py"),
        caption="💻 Jalankan skrip ini di komputer pribadi. Kode login dan password 2FA akan dimasukkan secara lokal, bukan dikirim ke bot.",
    )
    await message.answer(
        "🔗 <b>Hubungkan akun Telegram pribadi</b>\n\n"
        "1. Simpan kedua file yang dikirim bot dalam satu folder.\n"
        "2. Pastikan Python sudah terpasang, lalu jalankan:\n"
        "<code>pip install telethon cryptography</code>\n"
        "3. Jalankan perintah berikut; token akan diminta secara tersembunyi oleh skrip:\n"
        "<code>python connect_user_identity.py --public-key board_monitor_server_public.pem</code>\n"
        "4. Salin token dari pesan berikut ke prompt tersembunyi, lalu masukkan API_ID/API_HASH dari my.telegram.org, nomor Telegram, dan kode login/2FA di komputer.\n"
        "5. Buka file <code>board_monitor_encrypted_transfer.txt</code> yang dihasilkan dan kirim seluruh isinya ke chat ini.\n\n"
        "⏳ Token berlaku 20 menit dan hanya bisa dipakai sekali. Jangan pernah mengirim session string mentah.",
        parse_mode="HTML",
    )
    await message.answer(f"<code>{html.escape(token)}</code>", parse_mode="HTML")


@router.message(F.text.startswith("BM1:"))
async def receive_encrypted_personal_session(message: Message) -> None:
    user = message.from_user
    if user is None or not message.text:
        return
    if message.chat.type != "private":
        await message.answer("Demi keamanan, kirim transfer akun hanya melalui chat pribadi bot.")
        return
    try:
        payload = decrypt_session_transfer(message.text.strip())
        token = payload.get("token")
        session_string = payload.get("session_string")
        if not isinstance(token, str) or not isinstance(session_string, str) or not session_string:
            raise ValueError("Data transfer tidak lengkap.")
        # Parse locally before claiming the one-time token; malformed strings are rejected.
        StringSession(session_string)
    except (ValueError, RuntimeError):
        await message.answer("⚠️ Data terenkripsi tidak valid atau tidak cocok dengan server ini.")
        return

    now = datetime.now(timezone.utc)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    factory = get_session_factory()
    async with factory() as session:
        claimed = await session.execute(update(PendingSessionTransfer).where(
            PendingSessionTransfer.owner_id == user.id,
            PendingSessionTransfer.token_hash == token_hash,
            PendingSessionTransfer.consumed_at.is_(None),
            PendingSessionTransfer.expires_at > now,
        ).values(consumed_at=now))
        if claimed.rowcount != 1:
            await message.answer("⚠️ Token tidak ditemukan, sudah dipakai, atau kedaluwarsa. Jalankan /connect_telegram lagi.")
            return
        await session.commit()
        try:
            record = await save_monitoring_identity(
                session=session,
                label="personal",
                identity_type="user",
                session_string=session_string,
                owner_id=user.id,
            )
        except Exception:
            await session.rollback()
            await message.answer("⚠️ Session gagal disimpan. Jalankan /connect_telegram untuk membuat token baru.")
            return

    await message.answer(
        "✅ <b>Akun Telegram pribadi berhasil dihubungkan!</b>\n"
        f"ID koneksi: <code>{record.id}</code>\n"
        "Session disimpan dalam bentuk terenkripsi. Kode login dan password 2FA tidak dikirim ke bot.\n\n"
        "Gunakan /my_monitoring_accounts untuk melihat status atau /disconnect_telegram untuk memutus koneksi.",
        parse_mode="HTML",
    )


@router.message(Command("my_monitoring_accounts"))
async def list_personal_connections(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Informasi akun monitoring hanya dapat dilihat melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.scalar(select(MonitoringIdentity).where(
            MonitoringIdentity.owner_id == message.from_user.id,
            MonitoringIdentity.identity_type == "user",
            MonitoringIdentity.label == f"user:{message.from_user.id}:personal",
        ))
    if record is None:
        await message.answer("Belum ada akun Telegram pribadi yang terhubung. Gunakan /connect_telegram.")
        return
    await message.answer(
        "🔐 <b>Akun monitoring pribadi</b>\n"
        f"ID koneksi: <code>{record.id}</code>\n"
        f"Status: {'🟢 Aktif' if record.is_active else '⏸ Terputus'}\n"
        "Session tidak pernah ditampilkan.",
        parse_mode="HTML",
    )


@router.message(Command("disconnect_telegram"))
async def disconnect_personal_connection(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Koneksi akun pribadi hanya dapat dikelola melalui chat pribadi bot.")
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.scalar(select(MonitoringIdentity).where(
            MonitoringIdentity.owner_id == message.from_user.id,
            MonitoringIdentity.identity_type == "user",
            MonitoringIdentity.label == f"user:{message.from_user.id}:personal",
        ))
        if record is None or not record.is_active:
            await message.answer("Tidak ada koneksi akun pribadi yang aktif.")
            return
        record.is_active = False
        await session.commit()
    await message.answer(
        "⏸ Koneksi akun pribadi dinonaktifkan. Arsip dan konfigurasi board/sumber tetap disimpan. "
        "Board dan sumber yang memakai akun ini berhenti dipantau sampai koneksi diaktifkan kembali."
    )
