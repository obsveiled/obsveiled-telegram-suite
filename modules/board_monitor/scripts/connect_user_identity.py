"""Run locally to connect your own Telegram account to Board Monitor securely.

The login code and 2FA password stay on this computer. Only an RSA/AES-GCM encrypted
payload is produced; never send a raw Telethon session string to the bot.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import getpass
import json
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

_AAD = b"BoardMonitor/session-transfer/v1"


def b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def encrypt_payload(public_key_path: Path, token: str, session_string: str) -> str:
    public_key = serialization.load_pem_public_key(public_key_path.read_bytes())
    aes_key = AESGCM.generate_key(bit_length=256)
    nonce = secrets.token_bytes(12)
    plaintext = json.dumps(
        {"token": token, "session_string": session_string},
        separators=(",", ":"),
    ).encode("utf-8")
    ciphertext = AESGCM(aes_key).encrypt(nonce, plaintext, _AAD)
    encrypted_key = public_key.encrypt(
        aes_key,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=_AAD,
        ),
    )
    envelope = json.dumps({
        "key": b64(encrypted_key),
        "nonce": b64(nonce),
        "data": b64(ciphertext),
    }, separators=(",", ":")).encode("utf-8")
    return "BM1:" + base64.urlsafe_b64encode(envelope).decode("ascii").rstrip("=")


async def create_session(api_id: int, api_hash: str) -> str:
    phone = input("Nomor Telegram (format internasional): ").strip()
    if not phone:
        raise ValueError("Nomor telepon wajib diisi.")
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
        code = getpass.getpass("Kode login Telegram (tidak ditampilkan): ").strip()
        try:
            await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            password = getpass.getpass("Password verifikasi dua langkah (tidak ditampilkan): ")
            await client.sign_in(password=password)
        if not await client.is_user_authorized():
            raise RuntimeError("Login Telegram belum berhasil.")
        return client.session.save()
    finally:
        await client.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--token",
        help="Token sekali pakai dari bot (jika dihilangkan, akan diminta secara tersembunyi)",
    )
    parser.add_argument("--public-key", required=True, type=Path, help="File PEM dari bot")
    args = parser.parse_args()

    token = (args.token or getpass.getpass("Token sekali pakai dari bot (input disembunyikan): ")).strip()
    if not token:
        raise ValueError("Token sekali pakai wajib diisi.")

    api_id = int(input("API_ID dari my.telegram.org: ").strip())
    api_hash = getpass.getpass("API_HASH dari my.telegram.org: ").strip()
    session_string = asyncio.run(create_session(api_id, api_hash))
    payload = encrypt_payload(args.public_key, token, session_string)
    output = Path("board_monitor_encrypted_transfer.txt")
    output.write_text(payload, encoding="utf-8")
    try:
        output.chmod(0o600)
    except OSError:
        pass
    print("\nBerhasil. File terenkripsi dibuat:", output.resolve())
    print("Buka file itu, lalu kirim seluruh isinya ke chat bot.")
    print("Jangan kirim atau bagikan file session mentah. File ini hanya berisi ciphertext.")


if __name__ == "__main__":
    main()
