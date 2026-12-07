"""The HDFC SMS OTP comes from the clipboard (sms-otp-clip) or is typed."""
import io
import unittest
from unittest import mock

from src import guard, status


class ReadOtpTest(unittest.TestCase):
    def setUp(self):
        # Not a terminal, and no input waiting: read_otp only polls the clipboard.
        patches = [
            mock.patch.object(guard.sys, "stdin", io.StringIO("")),
            mock.patch.object(guard.select, "select", return_value=([], [], [])),
            mock.patch.object(guard.time, "sleep"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_new_six_digit_code_from_clipboard(self):
        with mock.patch.object(guard, "read_clipboard", return_value="123456"):
            self.assertEqual(guard.read_otp("OTP: ", 6, 3, baseline=""), ("123456", "clipboard"))

    def test_code_equal_to_baseline_is_ignored(self):
        with mock.patch.object(guard, "read_clipboard", return_value="123456"):
            self.assertEqual(guard.read_otp("OTP: ", 6, 0.05, baseline="123456"), (None, ""))

    def test_wrong_length_or_text_is_ignored(self):
        for value in ("12345", "1234567", "12a456", "Your OTP is 123456"):
            with self.subTest(value=value), mock.patch.object(guard, "read_clipboard", return_value=value):
                self.assertEqual(guard.read_otp("OTP: ", 6, 0.05, baseline=""), (None, ""))

    def test_typed_line_is_used(self):
        guard.select.select.return_value = ([guard.sys.stdin], [], [])
        guard.sys.stdin = io.StringIO("654321\n")
        with mock.patch.object(guard, "read_clipboard", return_value=""):
            self.assertEqual(guard.read_otp("OTP: ", 6, 3, baseline=""), ("654321", "typed"))


class StatusWriteTest(unittest.TestCase):
    def test_otp_status_carries_digits_and_auto(self):
        with mock.patch.object(status, "atomic_write_json") as write:
            status.write("otp-needed", "Enter the OTP.", digits=6, auto=True)
        data = write.call_args.args[1]
        self.assertEqual((data["stage"], data["digits"], data["auto"]), ("otp-needed", 6, True))

    def test_plain_status_has_no_otp_keys(self):
        with mock.patch.object(status, "atomic_write_json") as write:
            status.write("logged-in", "ok")
        self.assertNotIn("digits", write.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
