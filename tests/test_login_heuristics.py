import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from src.browser import looks_logged_out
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


def test_interactive_qr_login_raises_clear_error_on_timeout():
    """If the dashboard-ready selector never appears (QR not scanned in
    time, or HDFC changed its post-login markup), this should fail loudly
    with a clear message — not hang forever or silently continue."""
    page = _fake_page("https://now.hdfc.bank.in/retail-app/login")
    page.wait_for_selector.side_effect = PlaywrightTimeoutError("Timeout 240000ms exceeded")

    with pytest.raises(RuntimeError, match="Timed out"):
        _interactive_qr_login(page)
