import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.browser import looks_logged_out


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
