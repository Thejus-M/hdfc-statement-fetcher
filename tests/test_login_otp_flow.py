"""HDFC password login: the Kavach popup, the SMS-only choice, and the saved login page."""
import re
import unittest
from pathlib import Path

from src import login

SAVED_PAGE = Path(__file__).resolve().parent.parent / "output" / "debug_login.html"


class PickSmsOnlyTest(unittest.TestCase):
    def test_sms_only_is_picked(self):
        self.assertEqual(login._pick_sms_only(["SMS only", "SMS and email"]), 0)

    def test_order_does_not_matter(self):
        self.assertEqual(login._pick_sms_only(["SMS and email", "SMS only"]), 1)

    def test_only_combined_option_gives_none(self):
        self.assertIsNone(login._pick_sms_only(["SMS and email"]))

    def test_email_only_gives_none(self):
        self.assertIsNone(login._pick_sms_only(["Email only"]))

    def test_no_options_gives_none(self):
        self.assertIsNone(login._pick_sms_only([]))


class SavedPageTest(unittest.TestCase):
    def setUp(self):
        if not SAVED_PAGE.exists():
            self.skipTest("output/debug_login.html not saved in this checkout")
        self.html = SAVED_PAGE.read_text(encoding="utf-8", errors="ignore")

    def test_kavach_selectors_exist(self):
        for selector_id in ("bb-alert-dialog", "accordion-toggle-btn", "accordion-authenticator-list",
                            "accordion-mfa", "authenticator-list", "app-notification-btn"):
            with self.subTest(id=selector_id):
                self.assertRegex(self.html, rf'id="{re.escape(selector_id)}"')

    def test_app_notification_is_not_the_other_method_toggle(self):
        self.assertNotEqual(login.KAVACH_OTHER_METHOD, "#app-notification-btn")


if __name__ == "__main__":
    unittest.main()
