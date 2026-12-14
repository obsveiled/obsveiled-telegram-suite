import unittest
from types import SimpleNamespace
from unittest.mock import patch

from telethon.tl.types import Channel, Chat

from app.group_channel_manager.service import classify_member_dialog


class GroupChannelClassificationTests(unittest.TestCase):
    def dialog(self, entity):
        return SimpleNamespace(entity=entity)

    def test_regular_broadcast_channel_is_listed_as_channel(self):
        entity = Channel(id=1, title="News", photo=None, date=None, broadcast=True, megagroup=False)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "channels")

    def test_regular_megagroup_is_listed_as_group(self):
        entity = Channel(id=2, title="Community", photo=None, date=None, broadcast=False, megagroup=True)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "groups")

    def test_admin_or_creator_is_excluded(self):
        admin = Channel(id=3, title="Admin", photo=None, date=None, broadcast=True, megagroup=False,
                        admin_rights=object())
        creator = Channel(id=4, title="Owner", photo=None, date=None, broadcast=True, megagroup=False,
                          creator=True)
        self.assertIsNone(classify_member_dialog(self.dialog(admin)))
        self.assertIsNone(classify_member_dialog(self.dialog(creator)))

    def test_basic_group_regular_member_is_listed(self):
        entity = Chat(id=5, title="Basic group", photo=None, participants_count=10, date=None, version=1)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "groups")

    def test_basic_group_creator_is_excluded(self):
        entity = Chat(id=6, title="Owned group", photo=None, participants_count=10, date=None,
                      version=1, creator=True)
        self.assertIsNone(classify_member_dialog(self.dialog(entity)))

    def test_private_user_dialog_is_excluded(self):
        self.assertIsNone(classify_member_dialog(self.dialog(SimpleNamespace(id=7))))


if __name__ == "__main__":
    unittest.main()
