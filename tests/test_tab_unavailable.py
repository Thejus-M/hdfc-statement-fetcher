"""HDFC's "temporarily unavailable" in a card sub-tab is a FetchError (that card only), never "no rows"."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from playwright.sync_api import sync_playwright

from src import navigate
from src.guard import FetchError

PAGE = """<bb-credit-card-unbilled-tabs>
  <button class="active"><span>Settled</span></button><button><span>Unsettled</span></button>
</bb-credit-card-unbilled-tabs>
<bb-alert-ui>Sorry! It's not you, it's the system. This facility is temporarily unavailable.</bb-alert-ui>"""


def test_unavailable_tab_is_a_fetch_error():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chromium")
        page = browser.new_page()
        page.set_content(PAGE)
        with pytest.raises(FetchError, match="temporarily unavailable"):
            navigate.open_settled_tab(page)
        browser.close()
