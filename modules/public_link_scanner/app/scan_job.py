import asyncio
import base64
import csv
import io
import json
import logging
import os
import re
import time
import threading
from collections import defaultdict
from urllib.parse import urlparse

import requests
import qrcode
from PIL import Image, ImageDraw, ImageFont
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from telethon import TelegramClient, functions
from telethon.errors import (
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    FloodWaitError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession
from app.ownership import admined_public_channel_ownership

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scanner")

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_ID = int(os.environ["TELEGRAM_API_ID"])
API_HASH = os.environ["TELEGRAM_API_HASH"]
WORKER_URL = os.environ["WORKER_INTERNAL_URL"].rstrip("/")
INTERNAL_SECRET = os.environ["WORKER_INTERNAL_SECRET"]
REQUEST_ID = os.environ["REQUEST_ID"]
LOGIN_MODE = os.environ.get("LOGIN_MODE", "qr").lower()
if LOGIN_MODE not in {"qr", "otp"}:
    raise RuntimeError("LOGIN_MODE must be qr or otp")
LOGIN_INPUT_KEY = base64.b64decode(os.environ["LOGIN_INPUT_KEY"], validate=True)
if len(LOGIN_INPUT_KEY) != 32:
    raise RuntimeError("LOGIN_INPUT_KEY must decode to exactly 32 bytes")

BOT_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
MAX_DIALOGS = 80
MESSAGES_PER_DIALOG = 300
INPUT_TIMEOUT_SECONDS = 900
TELEGRAM_RPC_TIMEOUT_SECONDS = 120
CANCEL_EVENT = threading.Event()


async def wait_for_cancel():
    while not CANCEL_EVENT.is_set():
        await asyncio.sleep(0.25)


async def telegram_call(stage, operation):
    log.info("Telegram stage started: %s", stage)
    operation_task = asyncio.ensure_future(operation)
    cancel_task = asyncio.create_task(wait_for_cancel())
    try:
        done, _ = await asyncio.wait(
            {operation_task, cancel_task},
            timeout=TELEGRAM_RPC_TIMEOUT_SECONDS,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancel_task in done:
            operation_task.cancel()
            await asyncio.gather(operation_task, return_exceptions=True)
            raise RuntimeError("Proses dihentikan oleh pengguna")
        if operation_task not in done:
            operation_task.cancel()
            await asyncio.gather(operation_task, return_exceptions=True)
            log.error("Telegram stage timed out: %s", stage)
            raise TimeoutError(f"Telegram operation timed out: {stage}") from None
        result = await operation_task
    finally:
        cancel_task.cancel()
        await asyncio.gather(cancel_task, return_exceptions=True)

    log.info("Telegram stage completed: %s", stage)
    return result



def bot_call(method, data=None, files=None):
    last_error = None
    for attempt in range(4):
        try:
            # Multipart streams must be rewound before each retry; requests may
            # have consumed the previous attempt even when the connection failed.
            for file_value in (files or {}).values():
                stream = file_value[1] if isinstance(file_value, tuple) and len(file_value) > 1 else file_value
                if hasattr(stream, "seek"):
                    stream.seek(0)
            response = requests.post(
                f"{BOT_API}/{method}", data=data or {}, files=files, timeout=45
            )
            response.raise_for_status()
            result = response.json()
            if not result.get("ok"):
                raise RuntimeError(f"Telegram Bot API {method} failed")
            return result["result"]
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt == 3:
                break
            delay = min(2 ** attempt, 8)
            log.warning(
                "Telegram Bot API %s attempt %s failed (%s); retrying in %ss",
                method, attempt + 1, type(exc).__name__, delay
            )
            time.sleep(delay)
    raise RuntimeError(
        f"Telegram Bot API {method} failed after retries: {type(last_error).__name__}"
    ) from None


def say(chat_id, message):
    bot_call("sendMessage", {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True,
    })


def send_file(chat_id, filename, content, caption):
    bot_call(
        "sendDocument",
        {"chat_id": chat_id, "caption": caption},
        {"document": (filename, io.BytesIO(content), "application/octet-stream")},
    )



def make_result_image(me, rows):
    width = 1400
    row_height = 92
    height = 390 + max(1, len(rows)) * row_height

    image = Image.new("RGB", (width, height), "#101827")
    draw = ImageDraw.Draw(image)

    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    def font(size, bold=False):
        try:
            return ImageFont.truetype(bold_path if bold else font_path, size)
        except OSError:
            return ImageFont.load_default()

    title_font = font(43, True)
    section_font = font(27, True)
    body_font = font(24)
    small_font = font(19)

    username = getattr(me, "username", None) or "Tidak tersedia"

    draw.rounded_rectangle(
        (45, 40, width - 45, 230), radius=28, fill="#1d2b42"
    )
    draw.text((85, 75), "TELEGRAM PUBLIC LINK", font=title_font, fill="#ffffff")
    draw.text((85, 145), f"ACCOUNT: @{username}", font=body_font, fill="#a9c5e8")
    draw.text(
        (85, 185), f"{len(rows)} public link ditemukan",
        font=small_font, fill="#8ee6b0"
    )

    y = 275
    draw.text(
        (65, y), "PROFILE & CHANNEL YANG KAMU KELOLA",
        font=section_font, fill="#ffffff"
    )
    y += 65

    if not rows:
        draw.text(
            (75, y + 15),
            "Tidak ada public link dengan username yang ditemukan.",
            font=body_font,
            fill="#d1d9e6",
        )

    for index, row in enumerate(rows, 1):
        draw.rounded_rectangle(
            (55, y, width - 55, y + 76),
            radius=16,
            fill="#1d2b42",
        )

        if row["type"] == "profile":
            label = "PROFILE"
        elif row["ownership"] == "creator":
            label = "CREATOR"
        else:
            label = "ADMIN"
        draw.text(
            (78, y + 23), f"{index}. [{label}]",
            font=small_font, fill="#91b9ed"
        )
        draw.text(
            (300, y + 21), row["url"],
            font=body_font, fill="#ffffff"
        )

        status_color = (
            "#8ee6b0" if row["status"] == "resolvable" else "#f5c979"
        )
        draw.text(
            (width - 250, y + 23), row["status"].upper(),
            font=small_font, fill=status_color
        )
        y += row_height

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def send_photo(chat_id, content, caption):
    bot_call(
        "sendPhoto",
        {"chat_id": chat_id, "caption": caption},
        {"photo": ("scan_result.png", io.BytesIO(content), "image/png")},
    )


def internal_post(path, payload):
    response = requests.post(
        f"{WORKER_URL}{path}",
        json=payload,
        headers={"X-Internal-Secret": INTERNAL_SECRET},
        timeout=20,
    )
    try:
        response.raise_for_status()
    except requests.HTTPError:
        if response.status_code in (404, 409, 410):
            CANCEL_EVENT.set()
        raise
    return response


def claim_chat_id():
    for attempt in range(12):
        response = requests.post(
            f"{WORKER_URL}/internal/claim",
            json={"request_id": REQUEST_ID},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=20,
        )
        if response.status_code == 404 and attempt < 11:
            time.sleep(5)
            continue
        response.raise_for_status()
        result = response.json()
        return str(result["chat_id"]), str(result.get("login_mode", "qr"))
    raise RuntimeError("Scan request was not available after retries")


def decrypt_input(ciphertext):
    raw = base64.b64decode(ciphertext, validate=True)
    if len(raw) < 29:
        raise RuntimeError("Invalid encrypted input")
    plaintext = AESGCM(LOGIN_INPUT_KEY).decrypt(raw[:12], raw[12:], None)
    return json.loads(plaintext.decode("utf-8"))


def wait_for_input(chat_id, prompt, phase):
    # Activate exactly one expected input phase before prompting the user.
    internal_post(
        "/internal/phase",
        {"request_id": REQUEST_ID, "phase": phase},
    )
    say(chat_id, prompt)
    deadline = time.monotonic() + INPUT_TIMEOUT_SECONDS

    while time.monotonic() < deadline:
        if CANCEL_EVENT.is_set():
            raise RuntimeError("Proses dihentikan oleh pengguna")
        response = internal_post(
            "/internal/input",
            {"request_id": REQUEST_ID},
        )
        encrypted = response.json().get("value")
        if encrypted:
            payload = decrypt_input(encrypted)
            if payload.get("value") == "__CANCEL__":
                raise RuntimeError("Login dibatalkan oleh pengguna")
            if payload.get("phase") != phase:
                raise RuntimeError("Tahap input tidak sesuai")
            return payload["value"]
        time.sleep(2)

    raise TimeoutError("Waktu tunggu input login habis")


async def keep_worker_lease():
    while not CANCEL_EVENT.is_set():
        try:
            await asyncio.to_thread(
                internal_post,
                "/internal/heartbeat",
                {"request_id": REQUEST_ID},
            )
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status in (404, 409, 410):
                CANCEL_EVENT.set()
                log.info("Worker lease ended; stopping this request")
                return
            log.warning("Worker lease refresh failed: %s", type(exc).__name__)
        except Exception as exc:
            log.warning("Worker lease refresh failed: %s", type(exc).__name__)
        await asyncio.sleep(5)

class UserFacingError(Exception):
    """A safe, actionable login error that can be shown without leaking details."""


async def telegram_call_with_floodwait(chat_id, stage, operation_factory):
    """Respect one short Telegram FloodWait, then stop safely if it repeats."""
    try:
        return await telegram_call(stage, operation_factory())
    except FloodWaitError as exc:
        seconds = max(1, int(exc.seconds))
        if seconds > 15 * 60:
            raise UserFacingError(
                f"Telegram meminta jeda {seconds} detik. Scan dihentikan aman; "
                "coba lagi setelah batas waktu Telegram berakhir."
            ) from None
        say(
            chat_id,
            f"Telegram meminta jeda sementara ({seconds} detik) pada tahap {stage}. "
            "Aku menunggu sesuai batas Telegram sebelum melanjutkan.",
        )
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if CANCEL_EVENT.is_set():
                raise RuntimeError("Proses dihentikan oleh pengguna")
            await asyncio.sleep(min(1, deadline - time.monotonic()))
        if CANCEL_EVENT.is_set():
            raise RuntimeError("Proses dihentikan oleh pengguna")
        try:
            return await telegram_call(stage, operation_factory())
        except FloodWaitError as retry_exc:
            raise UserFacingError(
                f"Telegram masih membatasi permintaan ({int(retry_exc.seconds)} detik). "
                "Scan dihentikan aman agar tidak mengulang permintaan terlalu cepat."
            ) from None


async def wait_for_phone_login(client, chat_id):
    phone = await asyncio.to_thread(
        wait_for_input,
        chat_id,
        "Masukkan nomor telepon Telegram dengan format internasional (contoh: +628123456789). Kirim /cancel untuk membatalkan.",
        "phone",
    )
    try:
        # Keep one Telegram authorization request and its phone_code_hash alive
        # for this whole login. Do not force SMS: Telegram chooses the delivery
        # method, and Telethon's force_sms option is deprecated.
        sent_code = await telegram_call_with_floodwait(
            chat_id, "send_code_request", lambda: client.send_code_request(phone)
        )
        resend_count = 0
        resend_after = time.monotonic() + max(0, int(sent_code.timeout or 0))

        while True:
            delivery_type = type(sent_code.type).__name__
            if delivery_type == "SentCodeTypeApp":
                prompt = (
                    "Telegram mengirim kode ke aplikasi Telegram resmi. Catatan penting: "
                    "kode jenis ini langsung kedaluwarsa untuk login melalui klien pihak ketiga "
                    "seperti scanner ini, jadi jangan kirim kode dari notifikasi/aplikasi tersebut. "
                )
            else:
                prompt = (
                    "Masukkan kode terbaru yang dikirim Telegram melalui metode yang tersedia. "
                    "Abaikan kode lama. "
                )

            remaining = max(0, int(resend_after - time.monotonic()))
            if sent_code.next_type:
                prompt += (
                    f"Telegram menyediakan opsi pengiriman berikutnya; tunggu sekitar "
                    f"{remaining} detik lalu kirim /resend untuk memintanya. "
                )
            else:
                prompt += (
                    "Jika metode pengiriman saat ini tidak dapat digunakan, tunggu instruksi "
                    "Telegram lalu coba /resend. "
                )
            prompt += "Jangan bagikan kode ini. Kirim /cancel untuk membatalkan."

            code = await asyncio.to_thread(
                wait_for_input,
                chat_id,
                prompt,
                "otp",
            )
            if code == "__RESEND__":
                remaining = max(0, int(resend_after - time.monotonic()))
                if remaining:
                    say(
                        chat_id,
                        f"Belum bisa meminta kode berikutnya. Tunggu sekitar {remaining} detik, "
                        "lalu kirim /resend lagi.",
                    )
                    continue
                if resend_count >= 2:
                    raise UserFacingError(
                        "Batas permintaan ulang kode tercapai. Batalkan dengan /cancel, "
                        "tunggu beberapa saat, lalu mulai /scan otp lagi atau gunakan QR."
                    )
                resend_count += 1
                try:
                    sent_code = await telegram_call_with_floodwait(
                        chat_id,
                        "resend_code",
                        lambda: client(functions.auth.ResendCodeRequest(phone, sent_code.phone_code_hash)),
                    )
                except PhoneCodeExpiredError:
                    raise UserFacingError(
                        "Permintaan login ini sudah kedaluwarsa di sisi Telegram. "
                        "Batalkan dengan /cancel, lalu mulai /scan otp lagi atau gunakan QR."
                    ) from None
                resend_after = time.monotonic() + max(0, int(sent_code.timeout or 0))
                log.info(
                    "OTP delivery method changed/refreshed: %s; resend wait: %ss",
                    type(sent_code.type).__name__,
                    int(sent_code.timeout or 0),
                )
                say(
                    chat_id,
                    "Telegram sudah memproses permintaan kode berikutnya. "
                    "Gunakan hanya kode terbaru jika dikirim melalui metode yang dapat "
                    "digunakan untuk login aplikasi pihak ketiga.",
                )
                continue

            try:
                await telegram_call_with_floodwait(
                    chat_id,
                    "sign_in_otp",
                    lambda: client.sign_in(
                        phone=phone,
                        code=code,
                        phone_code_hash=sent_code.phone_code_hash,
                    ),
                )
                return
            except PhoneCodeExpiredError:
                say(
                    chat_id,
                    "Telegram menolak kode karena sudah kedaluwarsa. "
                    "Jika kode dikirim ke aplikasi Telegram resmi, memang kode itu tidak "
                    "dapat dipakai oleh klien pihak ketiga. Tunggu timer lalu kirim /resend, "
                    "atau gunakan /scan qr.",
                )
            except PhoneCodeInvalidError:
                say(
                    chat_id,
                    "Kode tidak cocok dengan permintaan login aktif. "
                    "Pastikan memakai kode terbaru dari metode pengiriman yang didukung, "
                    "atau tunggu timer lalu kirim /resend.",
                )
            finally:
                del code
    finally:
        del phone


async def wait_for_qr_login(client, chat_id):
    qr_login = await telegram_call_with_floodwait(
        chat_id, "qr_login", lambda: client.qr_login()
    )
    for attempt in range(6):
        # Keep the request busy: /cancel is still routed explicitly, while
        # arbitrary chat text must not be mistaken for a phone-number input.
        internal_post("/internal/phase", {"request_id": REQUEST_ID, "phase": "busy"})
        qr = qrcode.QRCode(box_size=9, border=4)
        qr.add_data(qr_login.url)
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        send_photo(
            chat_id,
            buffer.getvalue(),
            "Login resmi Telegram melalui QR. Buka Telegram di perangkat yang sudah login, "
            "pilih Settings > Devices > Link Desktop Device, lalu pindai QR ini. "
            "Jangan bagikan QR ini. QR akan diperbarui otomatis jika kedaluwarsa. "
            "Kirim /cancel untuk membatalkan.",
        )

        waiter = asyncio.create_task(
            telegram_call_with_floodwait(
                chat_id, "qr_login_wait", lambda: qr_login.wait(timeout=30)
            )
        )
        try:
            while not waiter.done():
                if CANCEL_EVENT.is_set():
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
                    raise RuntimeError("Proses dihentikan oleh pengguna")
                response = internal_post(
                    "/internal/input", {"request_id": REQUEST_ID}
                )
                encrypted = response.json().get("value")
                if encrypted:
                    payload = decrypt_input(encrypted)
                    if payload.get("value") == "__CANCEL__":
                        waiter.cancel()
                        try:
                            await waiter
                        except BaseException:
                            pass
                        raise RuntimeError("Login dibatalkan oleh pengguna")
                    raise RuntimeError("Input tidak terduga saat menunggu QR")
                await asyncio.sleep(2)
            return await waiter
        except asyncio.TimeoutError:
            if attempt == 5:
                raise TimeoutError("QR Telegram kedaluwarsa berulang kali")
            await qr_login.recreate()
        except Exception:
            if not waiter.done():
                waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            raise

    raise TimeoutError("QR Telegram tidak berhasil dipindai")

def extract_links(message_text):
    found = set()
    if not message_text:
        return found
    pattern = r"(?i)(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/[A-Za-z0-9_+/?=.-]+"
    for item in re.findall(pattern, message_text):
        item = item.rstrip(".,);]}")
        found.add(
            item if item.startswith(("http://", "https://")) else "https://" + item
        )
    for username in re.findall(r"(?<![\w/])@([A-Za-z][A-Za-z0-9_]{4,31})", message_text):
        found.add(f"https://t.me/{username}")
    return found


def entity_url(entity):
    username = getattr(entity, "username", None)
    return f"https://t.me/{username}" if username else None



async def scan_account(chat_id):
    client = TelegramClient(
        StringSession(),
        API_ID,
        API_HASH,
        timeout=30,
        connection_retries=2,
        retry_delay=2,
    )
    rows, seen = [], set()
    me = None

    def add(kind, url, source, ownership):
        if not url:
            return
        key = url.rstrip("/").lower()
        if key in seen:
            return
        seen.add(key)
        rows.append({
            "type": kind,
            "url": url,
            "source": source,
            "ownership": ownership,
            # Telegram returned this profile/channel as an owned/admined public entity.
            # A second resolveUsername RPC per result is unnecessary and can trigger FloodWait.
            "status": "resolvable",
        })

    try:
        await telegram_call("connect", client.connect())

        try:
            if LOGIN_MODE == "otp":
                await wait_for_phone_login(client, chat_id)
            else:
                await wait_for_qr_login(client, chat_id)
        except SessionPasswordNeededError:
            password = await asyncio.to_thread(
                wait_for_input,
                chat_id,
                "Telegram meminta verifikasi dua langkah. Masukkan password 2FA melalui chat privat ini. Kirim /cancel untuk membatalkan.",
                "2fa",
            )
            try:
                await telegram_call_with_floodwait(
                    chat_id, "sign_in_2fa", lambda: client.sign_in(password=password)
                )
            finally:
                del password

        # Disable /cancel once Telegram authorization is complete and scanning begins.
        internal_post("/internal/phase", {"request_id": REQUEST_ID, "phase": "busy"})

        if not await client.is_user_authorized():
            raise RuntimeError("Login Telegram tidak berhasil")

        say(chat_id, "Login berhasil. Mengambil username profil dan channel milikmu...")
        me = await telegram_call_with_floodwait(
            chat_id, "get_profile", lambda: client.get_me()
        )

        if getattr(me, "username", None):
            add("profile", entity_url(me), "account_profile", "account_username")

        result = await telegram_call_with_floodwait(
            chat_id,
            "get_owned_public_channels",
            lambda: client(functions.channels.GetAdminedPublicChannelsRequest()),
        )

        for entity in getattr(result, "chats", []):
            # GetAdminedPublicChannelsRequest already limits this result to
            # public channels administered by the authenticated account.
            # Keep both creator-owned and admin-managed channels.
            ownership = admined_public_channel_ownership(entity)
            add(
                "owned_public",
                entity_url(entity),
                "admined_public_channels",
                ownership,
            )

        if CANCEL_EVENT.is_set():
            raise RuntimeError("Proses dihentikan oleh pengguna")
        png_bytes = make_result_image(me, rows)
        if CANCEL_EVENT.is_set():
            raise RuntimeError("Proses dihentikan oleh pengguna")
        send_photo(
            chat_id,
            png_bytes,
            f"Scan selesai | {len(rows)} public link ditemukan",
        )

    finally:
        try:
            if client.is_connected() and await client.is_user_authorized():
                await client.log_out()
        except Exception as exc:
            log.error("Logout could not be confirmed: %s", type(exc).__name__)
            try:
                say(
                    chat_id,
                    "Peringatan: logout otomatis tidak terkonfirmasi. "
                    "Periksa Telegram Settings > Devices dan cabut sesi scanner "
                    "jika masih ada.",
                )
            except Exception:
                pass
        try:
            await client.disconnect()
        except Exception:
            pass


async def main():
    chat_id = None
    lease_task = None
    try:
        chat_id, login_mode = claim_chat_id()
        lease_task = asyncio.create_task(keep_worker_lease())
        global LOGIN_MODE
        LOGIN_MODE = login_mode.lower()
        if LOGIN_MODE not in {"qr", "otp"}:
            raise RuntimeError("Invalid login mode received from Worker")
        await scan_account(chat_id)
    except Exception as exc:
        # Never log exception details: RPC errors may contain user data.
        log.error("Scan failed: %s", type(exc).__name__)
        if chat_id and not CANCEL_EVENT.is_set():
            try:
                if isinstance(exc, UserFacingError):
                    say(chat_id, str(exc))
                else:
                    say(
                        chat_id,
                        "Scan/login gagal atau dibatalkan. "
                        "Silakan periksa instruksi dan coba lagi.",
                    )
            except Exception:
                pass
        raise
    finally:
        if lease_task:
            lease_task.cancel()
            try:
                await lease_task
            except asyncio.CancelledError:
                pass
        cleanup_ok = False
        for attempt in range(4):
            try:
                await asyncio.to_thread(
                    internal_post,
                    "/internal/finish",
                    {"request_id": REQUEST_ID},
                )
                cleanup_ok = True
                break
            except Exception as exc:
                if attempt < 3:
                    await asyncio.sleep(2 ** attempt)
                else:
                    log.error("Temporary login state cleanup failed: %s", type(exc).__name__)
        if not cleanup_ok:
            log.error("Request lease will expire and be recovered by the Worker")


if __name__ == "__main__":
    asyncio.run(main())
