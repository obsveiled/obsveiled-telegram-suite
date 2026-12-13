"""Hybrid encryption for transferring seller MTProto sessions to the bot.

The client encrypts session data with a random AES-GCM key, then wraps that key
with the server's RSA public key. Only the server holding the private key can open it.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings

_AAD = b"BoardMonitor/session-transfer/v1"
_PREFIX = "BM1:"


def _decode_urlsafe(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def load_transfer_private_key():
    encoded = get_settings().session_transfer_private_key_b64
    if not encoded:
        raise RuntimeError("SESSION_TRANSFER_PRIVATE_KEY_B64 belum dikonfigurasi.")
    try:
        pem = _decode_urlsafe(encoded)
        key = serialization.load_pem_private_key(pem, password=None)
    except Exception as exc:
        raise RuntimeError("Kunci privat transfer session tidak valid.") from exc
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise RuntimeError("Kunci privat transfer session harus RSA minimal 2048-bit.")
    return key


def export_transfer_public_key() -> bytes:
    return load_transfer_private_key().public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def decrypt_session_transfer(payload: str) -> dict[str, Any]:
    if not payload.startswith(_PREFIX) or len(payload) > 12000:
        raise ValueError("Format transfer session tidak valid.")
    try:
        envelope = json.loads(_decode_urlsafe(payload[len(_PREFIX):]).decode("utf-8"))
        encrypted_key = base64.b64decode(envelope["key"], validate=True)
        nonce = base64.b64decode(envelope["nonce"], validate=True)
        ciphertext = base64.b64decode(envelope["data"], validate=True)
        private_key = load_transfer_private_key()
        aes_key = private_key.decrypt(
            encrypted_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=_AAD,
            ),
        )
        plaintext = AESGCM(aes_key).decrypt(nonce, ciphertext, _AAD)
        result = json.loads(plaintext.decode("utf-8"))
    except RuntimeError:
        raise
    except Exception as exc:
        raise ValueError("Transfer terenkripsi rusak atau bukan untuk server ini.") from exc
    if not isinstance(result, dict):
        raise ValueError("Isi transfer tidak valid.")
    return result
