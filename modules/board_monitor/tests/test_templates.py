import unittest

from app.templates import (
    TEMPLATE_SPECS,
    get_default_template,
    render_template,
    validate_template,
)


class TemplateValidationTests(unittest.TestCase):
    def test_all_builtin_templates_are_valid(self):
        for key in TEMPLATE_SPECS:
            with self.subTest(template=key):
                self.assertEqual(validate_template(key, get_default_template(key)), [])

    def test_rejects_unknown_placeholder(self):
        errors = validate_template("start", "Halo {NAME}, {SECRET}")
        self.assertTrue(any("SECRET" in error for error in errors))

    def test_rejects_unsupported_html(self):
        errors = validate_template("start", "Halo <script>alert(1)</script>")
        self.assertTrue(any("script" in error for error in errors))

    def test_render_escapes_user_values(self):
        rendered = render_template(
            "start",
            "Halo <b>{NAME}</b>",
            {"NAME": "<Admin>"},
        )
        self.assertEqual(rendered, "Halo <b>&lt;Admin&gt;</b>")

    def test_mention_is_rendered_as_telegram_profile_link(self):
        rendered = render_template(
            "start",
            "{MENTION}",
            {"ID": 12345, "NAME": "Obsve"},
        )
        self.assertEqual(
            rendered,
            '<a href="tg://user?id=12345">Obsve</a>',
        )

    def test_board_added_template_supports_editable_confirmation_fields(self):
        rendered = render_template(
            "board_added",
            get_default_template("board_added"),
            {
                "BOARD_NAME": "<MasterPoll>",
                "BOARD_ID": 17,
                "MESSAGE_ID": 9001,
                "MONITORING_ACCOUNT": "Akun pribadi",
            },
        )
        self.assertIn("&lt;MasterPoll&gt;", rendered)
        self.assertIn("<code>17</code>", rendered)
        self.assertIn("<code>9001</code>", rendered)
        self.assertIn("Akun pribadi", rendered)

    def test_usage_limit_template_renders_plan_and_current_limit(self):
        rendered = render_template(
            "usage_limit",
            get_default_template("usage_limit"),
            {"PLAN": "VIP", "CURRENT_COUNT": 15, "USAGE_LIMIT": 15},
        )
        self.assertIn("VIP", rendered)
        self.assertIn("15/15", rendered)


if __name__ == "__main__":
    unittest.main()
