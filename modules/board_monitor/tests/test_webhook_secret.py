import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app import webhook


class WebhookSecretTests(unittest.IsolatedAsyncioTestCase):
    async def test_internal_adapter_rejects_missing_or_wrong_secret(self):
        with patch.object(webhook.settings, "internal_secret", "expected-secret"):
            with self.assertRaises(HTTPException) as missing:
                await webhook.receive_update(request=None, x_suite_internal_secret=None)
            self.assertEqual(missing.exception.status_code, 403)

            with self.assertRaises(HTTPException) as wrong:
                await webhook.receive_update(request=None, x_suite_internal_secret="wrong")
            self.assertEqual(wrong.exception.status_code, 403)

            # A correct secret passes authentication and reaches readiness validation.
            with self.assertRaises(HTTPException) as accepted:
                await webhook.receive_update(
                    request=None, x_suite_internal_secret="expected-secret"
                )
            self.assertEqual(accepted.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
