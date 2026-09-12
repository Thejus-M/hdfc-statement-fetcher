"""Scrapes the savings/current account transaction table.

IMPORTANT: this never calls page.goto() on an authenticated page. HDFC's
NetBanking force-logs-out on any full navigation/reload after login (its
own error page says so verbatim: "You are logged out because refresh/back
button is disabled on NetBanking!") — confirmed from a real captured debug
dump. So the caller (main.py) must get the user to click into this page
themselves first; this function only reads whatever is already on screen.

Selectors are a best guess at typical Angular Material table markup. If
they miss (find 0 rows), the rendered HTML is dumped to
output/debug_savings.html and an empty list is returned — check that file
and adjust SELECTORS below rather than guessing blind.
"""
from __future__ import annotations

import re

from playwright.sync_api import Page

from . import config

SELECTORS = {
    "row": "table tbody tr",
    "date_cell": 0,
    "description_cell": 1,
    "amount_cell": 2,
    "dr_cr_cell": 3,
}

_ACCOUNT_ID_RE = re.compile(r"selectedAccount=([0-9a-fA-F-]+)")


def fetch_savings_rows(page: Page) -> list[dict]:
    """Scrapes whatever transaction table is currently visible on `page`.
    Caller must have already navigated there via a real in-app click.
    """
    page.wait_for_timeout(1000)  # let any in-flight XHR finish rendering

    if not config.SAVINGS_ACCOUNT_ID:
        match = _ACCOUNT_ID_RE.search(page.url)
        if match:
            detected_id = match.group(1)
            print(f"Detected savings account id from the page: {detected_id}")
            config.set_env_var("HDFC_SAVINGS_ACCOUNT_ID", detected_id)
        else:
            print(
                "Could not detect an account id from the URL "
                f"({page.url!r}) — if this account has more than one "
                "account, you may need to click into one manually first."
            )

    rows = page.locator(SELECTORS["row"])
    count = rows.count()

    if count == 0:
        config.ensure_output_dir()
        debug_path = config.OUTPUT_DIR / "debug_savings.html"
        debug_path.write_text(page.content(), encoding="utf-8")
        print(
            f"No rows matched selector {SELECTORS['row']!r}. "
            f"Dumped the rendered page to {debug_path} — share it back "
            f"so the selector can be fixed."
        )
        return []

    raw_rows = []
    for i in range(count):
        cells = rows.nth(i).locator("td")
        if cells.count() < 3:
            continue
        raw_rows.append(
            {
                "date_text": cells.nth(SELECTORS["date_cell"]).inner_text().strip(),
                "description_text": cells.nth(SELECTORS["description_cell"]).inner_text().strip(),
                "amount_text": cells.nth(SELECTORS["amount_cell"]).inner_text().strip(),
                "dr_cr_text": (
                    cells.nth(SELECTORS["dr_cr_cell"]).inner_text().strip()
                    if cells.count() > SELECTORS["dr_cr_cell"]
                    else ""
                ),
            }
        )
    return raw_rows
