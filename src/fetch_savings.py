"""Scrapes the savings/current account transaction table.

Selectors are a best guess at typical Angular Material table markup. If
they miss (find 0 rows), the rendered HTML is dumped to
output/debug_savings.html and an empty list is returned — check that file
and adjust SELECTORS below rather than guessing blind.
"""
from __future__ import annotations

from playwright.sync_api import Page

from . import config

SELECTORS = {
    "row": "table tbody tr",
    "date_cell": 0,
    "description_cell": 1,
    "amount_cell": 2,
    "dr_cr_cell": 3,
}


def fetch_savings_rows(page: Page) -> list[dict]:
    url = config.SAVINGS_URL
    if config.SAVINGS_ACCOUNT_ID:
        url = f"{url};selectedAccount={config.SAVINGS_ACCOUNT_ID}/list"
    page.goto(url)
    page.wait_for_timeout(2000)  # let the SPA fetch + render the table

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
