import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


from src.browser import looks_logged_out
from src import login as login_mod
from src.guard import FetchError
from src.login import _interactive_qr_login


def _fake_page(url: str) -> MagicMock:
    page = MagicMock()
    page.url = url
    return page


def test_looks_logged_out_true_for_login_paths():
    assert looks_logged_out(_fake_page("https://now.hdfc.bank.in/retail-app/login"))
    assert looks_logged_out(_fake_page("https://now.hdfc.bank.in/auth/qr"))
    assert looks_logged_out(_fake_page("https://now.hdfc.bank.in/signin"))


def test_looks_logged_out_false_for_dashboard_paths():
    assert not looks_logged_out(_fake_page("https://now.hdfc.bank.in/retail-app/dashboard"))
    assert not looks_logged_out(
        _fake_page(
            "https://now.hdfc.bank.in/retail-app/my-accounts/transactions;selectedAccount=abc-123/list"
        )
    )


def test_interactive_qr_login_raises_clear_error_when_qr_not_scanned(monkeypatch):
    """If the QR is never scanned, the wait ends with a clear message after
    the timeout — not a hang, and not a silent continue."""
    monkeypatch.setattr(login_mod, "QR_LOGIN_TIMEOUT_MS", 0)
    page = _fake_page("https://now.hdfc.bank.in/retail-app/login")
    page.url = "https://now.hdfc.bank.in/auth/realms/login"
    page.locator.return_value.count.return_value = 0
    qr_img = MagicMock()
    qr_img.count.return_value = 0

    with pytest.raises(FetchError, match="wasn't scanned"):
        _interactive_qr_login(page, qr_img)


def test_interactive_qr_login_stops_at_once_on_login_error(monkeypatch):
    """HDFC's login error modal ends the wait immediately with its text."""
    page = _fake_page("https://now.hdfc.bank.in/auth/realms/login")
    page.url = "https://now.hdfc.bank.in/auth/realms/login"

    def locator(selector):
        loc = MagicMock()
        loc.count.return_value = 1 if "generalError" in selector else 0
        loc.first.inner_text.return_value = "Something went wrong" if "Message" in selector else "Error"
        return loc
    page.locator.side_effect = locator

    with pytest.raises(FetchError, match="Something went wrong"):
        _interactive_qr_login(page, MagicMock())
