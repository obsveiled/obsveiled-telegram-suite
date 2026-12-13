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


if __name__ == "__main__":
    unittest.main()
