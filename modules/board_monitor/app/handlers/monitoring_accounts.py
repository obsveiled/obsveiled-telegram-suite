"""Interactive QR/OTP login for user-owned MTProto monitoring accounts."""
from __future__ import annotations

import asyncio
import io
import logging
import time
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from telethon import TelegramClient, functions
from telethon.errors import PasswordHashInvalidError, PhoneCodeExpiredError, PhoneCodeInvalidError, SessionPasswordNeededError
from telethon.sessions import StringSession

from app.config import get_settings
from app.database import MonitoringIdentity, get_session_factory
from app.handlers.ui import render_callback
from app.session_vault import encrypt_session_string, save_monitoring_identity

router = Router(name="monitoring_accounts")
logger = logging.getLogger(__name__)
_login_clients: dict[int, TelegramClient] = {}
_qr_tasks: dict[int, asyncio.Task] = {}


class TelegramConnect(StatesGroup):
    choose_method = State()
    phone = State()
    code = State()
    password = State()
    qr_wait = State()


def _method_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📷 QR Code", callback_data="bm_login:qr"),
        InlineKeyboardButton(text="🔢 OTP", callback_data="bm_login:otp"),
    ], [InlineKeyboardButton(text="✖️ Batal", callback_data="bm_login:cancel")]])


async def _new_client() -> TelegramClient:
    settings = get_settings()
    if not settings.api_id or not settings.api_hash:
        raise RuntimeError("API_ID/API_HASH belum dikonfigurasi.")
    # StringSession stays in memory until encrypted persistence succeeds.
    client = TelegramClient(StringSession(), settings.api_id, settings.api_hash)
    await client.connect()
    return client


async def _save_client(user_id: int, client: TelegramClient, message: Message, state: FSMContext) -> None:
    session_string = client.session.save()
    if not session_string:
        raise RuntimeError("Telegram tidak menghasilkan session.")
    factory = get_session_factory()
    async with factory() as db:
        record = await save_monitoring_identity(
            session=db, label="personal", identity_type="user",
            session_string=session_string, owner_id=user_id,
        )
    await client.disconnect()
    _login_clients.pop(user_id, None)
    await state.clear()
    await message.answer(
        "✅ <b>Akun Telegram berhasil dihubungkan!</b>\n"
        f"ID koneksi: <code>{record.id}</code>\n"
        "Session tersimpan terenkripsi. Kode OTP dan password 2FA tidak disimpan.",
        parse_mode="HTML",
    )


async def _cancel_login(user_id: int, state: FSMContext) -> None:
    task = _qr_tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()
    client = _login_clients.pop(user_id, None)
    if client:
        try:
            await client.disconnect()
        except Exception:
            pass
    await state.clear()


@router.message(Command("connect_telegram"))
async def begin_personal_connection(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    if message.chat.type != "private":
        await message.answer("Hubungkan akun melalui chat pribadi bot.")
        return
    await _cancel_login(message.from_user.id, state)
    try:
        # Fail early on missing at-rest encryption configuration.
        encrypt_session_string("configuration-check")
        settings = get_settings()
        if not settings.api_id or not settings.api_hash:
            raise RuntimeError("API_ID/API_HASH belum dikonfigurasi.")
    except RuntimeError:
        await message.answer("⚠️ Koneksi belum dikonfigurasi lengkap oleh Owner.")
        return
    await state.set_state(TelegramConnect.choose_method)
    await message.answer("🔗 <b>Hubungkan akun Telegram</b>\nPilih metode login:", reply_markup=_method_keyboard(), parse_mode="HTML")


@router.callback_query(F.data.startswith("bm_login:"))
async def choose_login_method(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.message:
        return
    action = callback.data.split(":", 1)[1]
    if action == "cancel":
        await _cancel_login(callback.from_user.id, state)
        await render_callback(callback, "Koneksi dibatalkan.", parse_mode=None)
        await callback.answer()
        return
    if action not in {"qr", "otp"}:
        await callback.answer()
        return
    try:
        client = await _new_client()
        _login_clients[callback.from_user.id] = client
        if action == "otp":
            await state.set_state(TelegramConnect.phone)
            await render_callback(callback, "Kirim nomor Telegram dalam format internasional, contoh <code>+628...</code>.", parse_mode="HTML")
        else:
            qr = await client.qr_login()
            import qrcode
            image = qrcode.make(qr.url)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            await state.set_state(TelegramConnect.qr_wait)
            try:
                await callback.message.delete()
            except Exception:
                pass
            await callback.message.answer_photo(
                BufferedInputFile(buffer.getvalue(), filename="telegram_login_qr.png"),
                caption="📷 Pindai QR ini dari Telegram: Settings → Devices → Link Desktop Device. QR berlaku singkat.",
            )
            task = asyncio.create_task(_finish_qr(callback.from_user.id, qr, callback.message, state))
            _qr_tasks[callback.from_user.id] = task
    except Exception as exc:
        # Keep the full traceback in the server log so QR setup failures can be
        # diagnosed (the user-facing message must not expose credentials/tokens).
        logger.exception("Telegram login initialization failed (%s)", type(exc).__name__)
        await _cancel_login(callback.from_user.id, state)
        await render_callback(
            callback,
            "⚠️ Login gagal dimulai. Sistem mencatat detail error untuk diperiksa Owner. "
            "Coba lagi nanti; jangan kirim kode atau password ke siapa pun.",
            parse_mode=None,
        )
    await callback.answer()


async def _finish_qr(user_id: int, qr, message: Message, state: FSMContext) -> None:
    try:
        await qr.wait(timeout=120)
        client = _login_clients.get(user_id)
        if client is None:
            return
        await _save_client(user_id, client, message, state)
    except asyncio.CancelledError:
        raise
    except SessionPasswordNeededError:
        await state.set_state(TelegramConnect.password)
        await message.answer("Akun meminta verifikasi 2 langkah. Kirim password 2FA di chat pribadi ini. Password hanya dipakai sementara untuk login.")
    except Exception as exc:
        logger.info("Telegram QR login did not complete: %s", type(exc).__name__)
        client = _login_clients.pop(user_id, None)
        if client:
            await client.disconnect()
        await state.clear()
        await message.answer("⌛ QR kedaluwarsa atau login dibatalkan. Kirim /connect_telegram untuk mencoba lagi.")
    finally:
        _qr_tasks.pop(user_id, None)


@router.message(TelegramConnect.phone)
async def receive_phone(message: Message, state: FSMContext) -> None:
    if not message.from_user or not message.text:
        return
    phone = message.text.strip()
    if len(phone) < 8 or len(phone) > 20 or not phone.startswith("+") or not phone[1:].isdigit():
        await message.answer("Format nomor tidak valid. Kirim nomor internasional, misalnya +628...")
        return
    client = _login_clients.get(message.from_user.id)
    if not client:
        await state.clear()
        await message.answer("Sesi login berakhir. Kirim /connect_telegram lagi.")
        return
    try:
        sent = await client.send_code_request(phone)
        timeout = max(0, int(sent.timeout or 0))
        delivery = type(sent.type).__name__
        await state.update_data(
            phone=phone,
            phone_code_hash=sent.phone_code_hash,
            resend_after=time.monotonic() + timeout,
            resend_count=0,
            delivery_type=delivery,
        )
        await state.set_state(TelegramConnect.code)
        if delivery == "SentCodeTypeApp":
            prompt = (
                "Telegram mengirim kode ke aplikasi Telegram resmi. Kode jenis ini tidak dapat "
                "dipakai untuk login Telethon pada alur ini. Jangan masukkan kode dari aplikasi. "
            )
            if sent.next_type:
                prompt += (
                    f"Tunggu sekitar {timeout} detik, lalu kirim /resend_otp agar Telegram "
                    "mencoba metode pengiriman berikutnya (misalnya SMS), jika tersedia. "
                )
            else:
                prompt += (
                    "Telegram belum menawarkan metode pengiriman OTP lain. OTP mungkin tidak "
                    "tersedia untuk permintaan ini; QR dapat digunakan sebagai alternatif. "
                )
        else:
            prompt = (
                f"Telegram mengirim kode melalui {delivery}. Masukkan kode TERBARU dari metode "
                "tersebut. Abaikan kode lama. "
            )
            if sent.next_type:
                prompt += f"Jika kode belum diterima, tunggu sekitar {timeout} detik lalu kirim /resend_otp. "
        await message.answer(prompt + "Jangan bagikan kode ini ke siapa pun.")
    except Exception as exc:
        logger.warning("Telegram OTP request failed: %s", type(exc).__name__)
        await _cancel_login(message.from_user.id, state)
        await message.answer("⚠️ Tidak bisa meminta kode login. Periksa nomor dan coba /connect_telegram lagi.")


@router.message(TelegramConnect.code, Command("resend_otp"))
async def resend_otp(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    data = await state.get_data()
    client = _login_clients.get(message.from_user.id)
    if not client or not data.get("phone") or not data.get("phone_code_hash"):
        await _cancel_login(message.from_user.id, state)
        await message.answer("Sesi login berakhir. Kirim /connect_telegram lagi.")
        return
    remaining = max(0, int(float(data.get("resend_after", 0)) - time.monotonic()))
    if remaining:
        await message.answer(f"Belum bisa meminta kode berikutnya. Tunggu sekitar {remaining} detik, lalu coba /resend_otp lagi.")
        return
    count = int(data.get("resend_count", 0))
    if count >= 2:
        await message.answer("Batas permintaan ulang kode tercapai. Tunggu beberapa saat sebelum memulai login baru, atau gunakan QR.")
        return
    try:
        # Resend the existing authorization request using its active hash.
        # Do not call send_code_request here: that starts a new auth flow and can
        # invalidate the code/hash the user is currently waiting for.
        sent = await client(functions.auth.ResendCodeRequest(
            data["phone"], data["phone_code_hash"]
        ))
        timeout = max(0, int(sent.timeout or 0))
        delivery = type(sent.type).__name__
        await state.update_data(
            phone_code_hash=sent.phone_code_hash,
            resend_after=time.monotonic() + timeout,
            resend_count=count + 1,
            delivery_type=delivery,
        )
        if delivery == "SentCodeTypeApp":
            prompt = (
                "Telegram masih memilih pengiriman melalui aplikasi. Jangan masukkan kode dari aplikasi. "
                f"Tunggu sekitar {timeout} detik lalu coba /resend_otp lagi."
            )
        else:
            prompt = (
                f"Telegram memproses metode pengiriman berikutnya: {delivery}. "
                "Masukkan hanya kode TERBARU yang diterima. "
                + (f"Jika belum diterima, tunggu {timeout} detik lalu /resend_otp lagi." if sent.next_type else "")
            )
        await message.answer(prompt + " Jangan bagikan kode ini ke siapa pun.")
    except PhoneCodeExpiredError:
        # Do not discard the live client: allow the user to retry after Telegram's
        # authorization cooldown, or choose another login method.
        await message.answer(
            "Telegram masih menolak permintaan kode sebagai kedaluwarsa. "
            "Sesi login dipertahankan. Tunggu sebentar lalu coba /resend_otp lagi."
        )
    except Exception as exc:
        logger.exception("Telegram OTP resend failed (%s)", type(exc).__name__)
        await message.answer("⚠️ Telegram belum bisa mengirim kode berikutnya. Sesi tetap aktif; tunggu sebentar lalu coba /resend_otp lagi.")


@router.message(TelegramConnect.code)
async def receive_code(message: Message, state: FSMContext) -> None:
    if not message.from_user or not message.text:
        return
    code = "".join(message.text.split())
    # OTPs are sensitive: remove the submitted code from the chat where possible.
    try:
        await message.delete()
    except Exception:
        pass
    if not code.isdigit() or not 4 <= len(code) <= 8:
        await message.answer("Format kode tidak valid. Kirim angka OTP dari Telegram.")
        return
    data = await state.get_data()
    client = _login_clients.get(message.from_user.id)
    if not client or not data.get("phone") or not data.get("phone_code_hash"):
        await _cancel_login(message.from_user.id, state)
        await message.answer("Sesi login berakhir. Kirim /connect_telegram lagi.")
        return
    if data.get("delivery_type") == "SentCodeTypeApp":
        await message.answer(
            "Kode dari aplikasi Telegram resmi tidak dapat dipakai pada metode login ini. "
            "Tunggu waktu yang ditentukan lalu kirim /resend_otp jika Telegram menawarkan metode lain."
        )
        return
    try:
        await client.sign_in(phone=data["phone"], code=code, phone_code_hash=data["phone_code_hash"])
        await _save_client(message.from_user.id, client, message, state)
    except SessionPasswordNeededError:
        await state.set_state(TelegramConnect.password)
        await message.answer("Akun memakai verifikasi 2 langkah. Kirim password 2FA di chat pribadi ini. Password hanya dipakai sementara untuk login.")
    except PhoneCodeInvalidError:
        # Keep the live Telethon client and original phone_code_hash so the user
        # can retry without requesting a new OTP (which invalidates the old one).
        await message.answer("⚠️ Kode OTP tidak cocok. Kirim ulang kode terbaru yang Telegram kirim. Jangan minta kode baru dulu.")
    except PhoneCodeExpiredError:
        await message.answer(
            "⌛ Telegram menyatakan kode ini sudah tidak berlaku. "
            "Jangan minta kode baru otomatis karena itu bisa membatalkan kode aktif. "
            "Tunggu waktu yang ditentukan Telegram lalu kirim /resend_otp, atau gunakan QR."
        )
    except Exception as exc:
        logger.warning("Telegram OTP sign-in failed: %s", type(exc).__name__)
        await _cancel_login(message.from_user.id, state)
        await message.answer("⚠️ Login gagal karena kendala Telegram. Kirim /connect_telegram untuk mulai ulang.")


@router.message(TelegramConnect.password)
async def receive_2fa_password(message: Message, state: FSMContext) -> None:
    if not message.from_user or not message.text:
        return
    password = message.text
    client = _login_clients.get(message.from_user.id)
    try:
        # Remove the password message from chat history as soon as it is received.
        try:
            await message.delete()
        except Exception:
            pass
        if not client:
            raise RuntimeError("Login session expired.")
        await client.sign_in(password=password)
        await _save_client(message.from_user.id, client, message, state)
    except PasswordHashInvalidError:
        await state.set_state(TelegramConnect.password)
        await message.answer("⚠️ Password 2FA tidak cocok. Coba kirim password 2FA lagi.")
    except Exception as exc:
        logger.warning("Telegram 2FA sign-in failed: %s", type(exc).__name__)
        await _cancel_login(message.from_user.id, state)
        await message.answer("⚠️ Login 2FA gagal karena kendala Telegram. Kirim /connect_telegram untuk mulai ulang.")


@router.message(Command("cancel_connect"))
async def cancel_connection(message: Message, state: FSMContext) -> None:
    if message.from_user:
        await _cancel_login(message.from_user.id, state)
    await message.answer("Koneksi Telegram dibatalkan.")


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
        "Session tidak pernah ditampilkan.", parse_mode="HTML",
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
    await message.answer("⏸ Koneksi akun pribadi dinonaktifkan. Arsip dan konfigurasi board/sumber tetap disimpan.")
