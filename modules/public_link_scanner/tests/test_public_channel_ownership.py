import unittest
from types import SimpleNamespace

from app.ownership import admined_public_channel_ownership


class PublicChannelOwnershipTests(unittest.TestCase):
    def test_creator_channel_is_labelled_creator(self):
        self.assertEqual(
            admined_public_channel_ownership(SimpleNamespace(creator=True)),
            "creator",
        )

    def test_delegated_admin_channel_is_labelled_admin(self):
        self.assertEqual(
            admined_public_channel_ownership(
                SimpleNamespace(creator=False, admin_rights=object())
            ),
            "admin",
        )


if __name__ == "__main__":
    unittest.main()
