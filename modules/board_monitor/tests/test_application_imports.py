import unittest


class ApplicationImportTests(unittest.TestCase):
    def test_bot_modules_import(self):
        import app.main  # noqa: F401
        import app.middleware  # noqa: F401
        import app.combined  # noqa: F401
        import app.handlers.owner_templates  # noqa: F401
        import app.handlers.start  # noqa: F401
        import app.handlers.request_boards  # noqa: F401
        import app.handlers.keyword_alert  # noqa: F401
        import app.handlers.monitoring_accounts  # noqa: F401
        import app.session_transfer  # noqa: F401
        import app.handlers.menu  # noqa: F401
        import app.handlers.owner_dashboard  # noqa: F401
        import app.handlers.destinations  # noqa: F401
        import app.monitoring.worker  # noqa: F401
        import app.suite_runtime  # noqa: F401
        import app.webhook  # noqa: F401
        from app.webhook import app as webhook_app, build_dispatcher
        dispatcher = build_dispatcher()
        self.assertIsNotNone(dispatcher)
        from app.database import Base
        self.assertIn(
            "/internal/telegram/update",
            {route.path for route in webhook_app.routes},
        )
        self.assertIn("fsm_records", Base.metadata.tables)
        from app.config import Settings
        settings = Settings(_env_file=None, BOARD_MONITOR_INTERNAL_SECRET="secret")
        self.assertEqual(settings.internal_secret, "secret")


if __name__ == "__main__":
    unittest.main()
