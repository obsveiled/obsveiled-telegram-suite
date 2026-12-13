import base64
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.session_transfer import decrypt_session_transfer

_AAD = b"BoardMonitor/session-transfer/v1"


class SessionTransferTests(unittest.TestCase):
    def setUp(self):
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = self.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.private_setting = base64.urlsafe_b64encode(pem).decode().rstrip("=")

    def _payload(self, value):
        aes_key = AESGCM.generate_key(bit_length=256)
        nonce = b"0123456789ab"
        ciphertext = AESGCM(aes_key).encrypt(
            nonce, json.dumps(value).encode(), _AAD
        )
        encrypted_key = self.private_key.public_key().encrypt(
            aes_key,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA256()),
                algorithm=hashes.SHA256(),
                label=_AAD,
            ),
        )
        envelope = json.dumps({
            "key": base64.b64encode(encrypted_key).decode(),
            "nonce": base64.b64encode(nonce).decode(),
            "data": base64.b64encode(ciphertext).decode(),
        }).encode()
        return "BM1:" + base64.urlsafe_b64encode(envelope).decode().rstrip("=")

    def test_decrypts_valid_hybrid_envelope(self):
        payload = self._payload({"token": "one-time-token", "session_string": "opaque-session"})
        with patch(
            "app.session_transfer.get_settings",
            return_value=SimpleNamespace(session_transfer_private_key_b64=self.private_setting),
        ):
            result = decrypt_session_transfer(payload)
        self.assertEqual(result["token"], "one-time-token")
        self.assertEqual(result["session_string"], "opaque-session")

    def test_rejects_invalid_prefix(self):
        with self.assertRaises(ValueError):
            decrypt_session_transfer("not-a-transfer")


if __name__ == "__main__":
    unittest.main()
