"""Interactive QR/OTP login for user-owned MTProto monitoring accounts."""
from __future__ import annotations

import asyncio
import html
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
_login_prompt_msgs: dict[int, list[tuple[int, int]]] = {}


def _track_prompt_msg(user_id: int, chat_id: int, message_id: int) -> None:
    _login_prompt_msgs.setdefault(user_id, []).append((chat_id, message_id))


async def _clear_prompt_msgs(bot, user_id: int) -> None:
    items = _login_prompt_msgs.pop(user_id, [])
    if bot is None:
        return
    for chat_id, msg_id in items:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass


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
    account_name = None
    account_username = None
    account_telegram_id = None
    try:
        me = await client.get_me()
        if me is not None:
            parts = [getattr(me, "first_name", "") or "", getattr(me, "last_name", "") or ""]
            account_name = " ".join(part for part in parts if part).strip() or None
            account_username = getattr(me, "username", None)
            account_telegram_id = getattr(me, "id", None)
    except Exception as exc:
        logger.warning("Could not fetch connected account profile: %s", type(exc).__name__)
    factory = get_session_factory()
    async with factory() as db:
        record = await save_monitoring_identity(
            session=db, label="personal", identity_type="user",
            session_string=session_string, owner_id=user_id,
            account_name=account_name,
            account_username=account_username,
            account_telegram_id=account_telegram_id,
        )
    await client.disconnect()
    _login_clients.pop(user_id, None)
    await _clear_prompt_msgs(message.bot, user_id)
    await state.clear()
    display_name = html.escape(account_name or "Akun Telegram")
    uname_line = f"\nUsername: @{html.escape(account_username)}" if account_username else ""
    id_line = f"\nID Akun: <code>{account_telegram_id}</code>" if account_telegram_id else ""
    await message.answer(
        "✅ <b>Akun Telegram berhasil dihubungkan!</b>\n"
        f"Nama: <b>{display_name}</b>{uname_line}{id_line}\n"
        f"ID koneksi: <code>{record.id}</code>\n"
        "Session tersimpan terenkripsi. Kode OTP dan password 2FA tidak disimpan.",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔌 Lihat Akun Pemantau", callback_data="worker:panel")]
        ]),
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
            _tracked_qr = await callback.message.answer_photo(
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
    await _clear_prompt_msgs(message.bot, message.from_user.id)
    await message.answer("Koneksi Telegram dibatalkan.")


async def _build_worker_panel(owner_id: int) -> tuple[str, InlineKeyboardMarkup]:
    factory = get_session_factory()
    async with factory() as session:
        records = list((await session.scalars(
            select(MonitoringIdentity).where(
                MonitoringIdentity.owner_id == owner_id,
                MonitoringIdentity.identity_type == "user",
            ).order_by(MonitoringIdentity.id)
        )).all())

    kb_rows: list[list[InlineKeyboardButton]] = []
    if not records:
        text = (
            "<b>🔌 Panel Akun Pemantau (Worker)</b>\n\n"
            "Belum ada akun Telegram pribadi yang terhubung.\n"
            "Tekan tombol di bawah untuk menghubungkan akun via QR atau OTP."
        )
    else:
        lines = ["<b>🔌 Panel Akun Pemantau (Worker)</b>\n"]
        for rec in records:
            status = "🟢 Aktif" if rec.is_active else "⏸ Nonaktif"
            if rec.account_name:
                name_str = html.escape(rec.account_name)
                uname_str = f" (@{html.escape(rec.account_username)})" if rec.account_username else ""
                tg_id_str = f"\n  ID Akun: <code>{rec.account_telegram_id}</code>" if rec.account_telegram_id else ""
                identity_info = f"<b>{name_str}</b>{uname_str}{tg_id_str}"
            else:
                identity_info = "<i>Profil belum tersimpan (hubungkan ulang untuk menampilkan nama)</i>"
            lines.append(
                f"• Koneksi <code>#{rec.id}</code> — {status}\n"
                f"  {identity_info}"
            )
            toggle_label = f"⏸ Nonaktifkan #{rec.id}" if rec.is_active else f"▶️ Aktifkan #{rec.id}"
            kb_rows.append([
                InlineKeyboardButton(text=toggle_label, callback_data=f"worker:toggle:{rec.id}"),
                InlineKeyboardButton(text=f"🗑 Hapus #{rec.id}", callback_data=f"worker:del:{rec.id}"),
            ])
        lines.append("\n<i>Session selalu tersimpan terenkripsi dan tidak pernah ditampilkan.</i>")
        text = "\n\n".join(lines)

    kb_rows.append([InlineKeyboardButton(text="➕ Hubungkan / Ganti Akun", callback_data="worker:connect")])
    kb_rows.append([InlineKeyboardButton(text="↩ Board Monitor", callback_data="suite:board_monitor")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb_rows)


@router.message(Command("my_monitoring_accounts"))
async def list_personal_connections(message: Message) -> None:
    if message.from_user is None:
        return
    if message.chat.type != "private":
        await message.answer("Informasi akun monitoring hanya dapat dilihat melalui chat pribadi bot.")
        return
    text, markup = await _build_worker_panel(message.from_user.id)
    await message.answer(text, parse_mode="HTML", reply_markup=markup)


@router.callback_query(F.data == "worker:panel")
async def cb_worker_panel(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    text, markup = await _build_worker_panel(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "worker:connect")
async def cb_worker_connect(callback: CallbackQuery, state: FSMContext) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    await _cancel_login(callback.from_user.id, state)
    await state.set_state(TelegramConnect.choose_method)
    await render_callback(
        callback,
        "🔐 <b>Hubungkan Akun Telegram Pemantau</b>\n"
        "Pilih metode login (QR Code lebih cepat, OTP memakai nomor telepon).\n"
        "Session akan disimpan terenkripsi. OTP & password 2FA langsung dihapus.",
        parse_mode="HTML",
        reply_markup=_method_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("worker:toggle:"))
async def cb_worker_toggle(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("ID tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.get(MonitoringIdentity, int(raw_id))
        if record is None or record.identity_type != "user" or record.owner_id != callback.from_user.id:
            await callback.answer("Akun tidak ditemukan.", show_alert=True)
            return
        record.is_active = not record.is_active
        await session.commit()
    text, markup = await _build_worker_panel(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)
    await callback.answer("Status akun diperbarui.")


@router.callback_query(F.data.startswith("worker:del:"))
async def cb_worker_delete_ask(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("ID tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.get(MonitoringIdentity, int(raw_id))
        if record is None or record.identity_type != "user" or record.owner_id != callback.from_user.id:
            await callback.answer("Akun tidak ditemukan.", show_alert=True)
            return
        display = html.escape(record.account_name or f"Koneksi #{record.id}")
    await render_callback(
        callback,
        f"<b>🗑 Hapus Akun Pemantau</b>\n\n"
        f"Yakin ingin menghapus koneksi <b>{display}</b> (<code>#{raw_id}</code>)?\n"
        "<i>Arsip board dan keyword yang sudah tersimpan tetap aman.</i>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Ya, Hapus", callback_data=f"worker:del_ok:{raw_id}"),
            InlineKeyboardButton(text="❌ Batal", callback_data="worker:panel"),
        ]]),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("worker:del_ok:"))
async def cb_worker_delete_confirm(callback: CallbackQuery) -> None:
    if callback.message is None or callback.message.chat.type != "private":
        await callback.answer("Khusus chat pribadi bot.", show_alert=True)
        return
    raw_id = (callback.data or "").split(":", 2)[2]
    if not raw_id.isdigit():
        await callback.answer("ID tidak valid.", show_alert=True)
        return
    factory = get_session_factory()
    async with factory() as session:
        record = await session.get(MonitoringIdentity, int(raw_id))
        if record is None or record.identity_type != "user" or record.owner_id != callback.from_user.id:
            await callback.answer("Akun tidak ditemukan.", show_alert=True)
            return
        await session.delete(record)
        await session.commit()
    await callback.answer("Akun pemantau dihapus.")
    text, markup = await _build_worker_panel(callback.from_user.id)
    await render_callback(callback, text, parse_mode="HTML", reply_markup=markup)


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
        "⏸ Koneksi akun pribadi dinonaktifkan. Arsip dan konfigurasi board/sumber tetap disimpan.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔌 Buka Panel Akun Pemantau", callback_data="worker:panel")]
        ]),
    )
