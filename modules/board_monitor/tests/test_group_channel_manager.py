import unittest
from types import SimpleNamespace

from telethon.tl.types import Channel, Chat

from app.group_channel_manager.service import (
    _matches_role_filter,
    classify_dialog_role,
    classify_member_dialog,
)


class GroupChannelClassificationTests(unittest.TestCase):
    def dialog(self, entity):
        return SimpleNamespace(entity=entity)

    def test_regular_broadcast_channel_is_listed_as_channel(self):
        entity = Channel(id=1, title="News", photo=None, date=None, broadcast=True, megagroup=False)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "channels")
        self.assertEqual(classify_dialog_role(self.dialog(entity)), ("channels", "member"))

    def test_regular_megagroup_is_listed_as_group(self):
        entity = Channel(id=2, title="Community", photo=None, date=None, broadcast=False, megagroup=True)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "groups")
        self.assertEqual(classify_dialog_role(self.dialog(entity)), ("groups", "member"))

    def test_admin_or_creator_is_excluded_from_member_only_but_labeled_in_role(self):
        admin = Channel(
            id=3, title="Admin", photo=None, date=None,
            broadcast=True, megagroup=False, admin_rights=object(),
        )
        creator = Channel(
            id=4, title="Owner", photo=None, date=None,
            broadcast=True, megagroup=False, creator=True,
        )
        self.assertIsNone(classify_member_dialog(self.dialog(admin)))
        self.assertIsNone(classify_member_dialog(self.dialog(creator)))
        self.assertEqual(classify_dialog_role(self.dialog(admin)), ("channels", "admin"))
        self.assertEqual(classify_dialog_role(self.dialog(creator)), ("channels", "owner"))

    def test_basic_group_regular_member_is_listed(self):
        entity = Chat(id=5, title="Basic group", photo=None, participants_count=10, date=None, version=1)
        self.assertEqual(classify_member_dialog(self.dialog(entity)), "groups")
        self.assertEqual(classify_dialog_role(self.dialog(entity)), ("groups", "member"))

    def test_basic_group_creator_is_excluded_from_member_only(self):
        entity = Chat(
            id=6, title="Owned group", photo=None, participants_count=10, date=None,
            version=1, creator=True,
        )
        self.assertIsNone(classify_member_dialog(self.dialog(entity)))
        self.assertEqual(classify_dialog_role(self.dialog(entity)), ("groups", "owner"))

    def test_private_user_dialog_is_excluded(self):
        self.assertIsNone(classify_member_dialog(self.dialog(SimpleNamespace(id=7))))
        self.assertIsNone(classify_dialog_role(self.dialog(SimpleNamespace(id=7))))

    def test_role_filter_matching(self):
        self.assertTrue(_matches_role_filter("member", "all"))
        self.assertTrue(_matches_role_filter("admin", "all"))
        self.assertTrue(_matches_role_filter("owner", "all"))
        self.assertTrue(_matches_role_filter("member", "member"))
        self.assertFalse(_matches_role_filter("admin", "member"))
        self.assertFalse(_matches_role_filter("owner", "member"))
        self.assertTrue(_matches_role_filter("admin", "admin"))
        self.assertTrue(_matches_role_filter("owner", "admin"))
        self.assertFalse(_matches_role_filter("member", "admin"))


if __name__ == "__main__":
    unittest.main()
