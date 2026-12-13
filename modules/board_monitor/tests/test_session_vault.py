import unittest

from cryptography.fernet import Fernet

from app.session_vault import decrypt_session_string, encrypt_session_string


class SessionVaultTests(unittest.TestCase):
    def setUp(self):
        self.key = Fernet.generate_key().decode("ascii")

    def test_session_round_trip(self):
        session_value = "1AABsensitive-telethon-session"
        encrypted = encrypt_session_string(session_value, self.key)
        self.assertNotEqual(encrypted, session_value)
        self.assertEqual(decrypt_session_string(encrypted, self.key), session_value)

    def test_wrong_key_cannot_decrypt_session(self):
        encrypted = encrypt_session_string("private-session", self.key)
        other_key = Fernet.generate_key().decode("ascii")
        with self.assertRaises(ValueError):
            decrypt_session_string(encrypted, other_key)

    def test_empty_session_is_rejected(self):
        with self.assertRaises(ValueError):
            encrypt_session_string("", self.key)


if __name__ == "__main__":
    unittest.main()
