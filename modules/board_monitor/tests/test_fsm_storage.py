import unittest

from aiogram.fsm.storage.base import BaseStorage, StorageKey

from app.fsm_storage import PersistentFSMStorage, _serialize_key


class PersistentFSMStorageTests(unittest.TestCase):
    def test_storage_implements_aiogram_storage_contract(self):
        storage = PersistentFSMStorage()
        self.assertIsInstance(storage, BaseStorage)

    def test_storage_key_is_stable_and_separates_users(self):
        first = StorageKey(bot_id=1, chat_id=10, user_id=20)
        same = StorageKey(bot_id=1, chat_id=10, user_id=20)
        other = StorageKey(bot_id=1, chat_id=10, user_id=21)
        self.assertEqual(_serialize_key(first), _serialize_key(same))
        self.assertNotEqual(_serialize_key(first), _serialize_key(other))


if __name__ == "__main__":
    unittest.main()
