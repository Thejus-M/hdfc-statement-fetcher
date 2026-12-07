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


class ChannelPopupTest(unittest.TestCase):
    """The real "Get an OTP using:" markup: a hidden template and a visible copy share ids."""

    def setUp(self):
        from bs4 import BeautifulSoup
        html = (Path(__file__).resolve().parent / "fixtures" / "hdfc_channel_popup.html").read_text(encoding="utf-8")
        self.soup = BeautifulSoup(html, "html.parser")
        self.dialog = self.soup.select_one("#bb-alert-dialog")

    def test_ids_repeat_so_the_visible_copy_is_needed(self):
        self.assertEqual(len(self.soup.select(login.CHANNEL_OPTIONS)), 2)
        self.assertEqual(len(self.soup.select(login.GET_OTP_BUTTON)), 2)

    def test_sms_only_label_is_the_sms_radio(self):
        label = self.dialog.select_one(login.SMS_ONLY_LABEL)
        self.assertIsNotNone(label)
        self.assertNotIn("mail", label.get_text().lower())
        self.assertEqual(self.dialog.select_one(login.SMS_ONLY_RADIO)["value"], "SMS")

    def test_pick_sms_only_on_real_labels(self):
        labels = [l.get_text() for l in self.dialog.select("#channel-selection-options label.radio-label")]
        self.assertEqual(login._pick_sms_only(labels), 0)
        self.assertEqual(login._pick_sms_only(list(reversed(labels))), 1)

    def test_get_otp_button_text(self):
        self.assertEqual(self.dialog.select_one(login.GET_OTP_BUTTON).get_text().strip(), "Get OTP")


class SavedPageTest(unittest.TestCase):
    def setUp(self):
        if not SAVED_PAGE.exists():
            self.skipTest("output/debug_login.html not saved in this checkout")
        self.html = SAVED_PAGE.read_text(encoding="utf-8", errors="ignore")

    def test_kavach_selectors_exist(self):
        for selector_id in ("accordion-toggle-btn",
                            "accordion-mfa", "authenticator-list", "app-notification-btn"):
            with self.subTest(id=selector_id):
                self.assertRegex(self.html, rf'id="{re.escape(selector_id)}"')

    def test_app_notification_is_not_the_other_method_toggle(self):
        self.assertNotEqual(login.KAVACH_OTHER_METHOD, "#app-notification-btn")


if __name__ == "__main__":
    unittest.main()
