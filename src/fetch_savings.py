"""Scrapes the savings/current account transaction table.

IMPORTANT: this never calls page.goto() on an authenticated page. HDFC's
NetBanking force-logs-out on any full navigation/reload after login (its
own error page says so verbatim: "You are logged out because refresh/back
button is disabled on NetBanking!") — confirmed from a real captured debug
dump. So the caller (main.py) must get the user to click into this page
themselves first; this function only reads whatever is already on screen.

Real markup (confirmed from a captured, authenticated page dump — this is
NOT a <table>, it's a Backbase accordion list):

  <bb-transactions-wrapper>
    <div class="accordion-item" id="transaction_panel_0">
      ...
      <div id="transaction-date-0">12 Sept 2026</div>
      <div id="transaction-info-0">
        <div>UPI-SOME MERCHANT-...</div>
        <div class="bb-subheader ...">Ref. no. 600000000001</div>
      </div>
      <span id="transaction-amount-type" class="d-none">Debit</span>
      <div id="transaction-amount-0">
        <bb-custom-amount-ui>...₹129.00...</bb-custom-amount-ui>
        <div class="closing-balance">Closing balance ...₹16,517.54...</div>
      </div>
    </div>

Notes:
- The date/info/amount ids are numbered per row, but the hidden
  Debit/Credit `<span>` reuses the same literal id on every row (an
  Angular templating quirk) — scoping the locator to each row element
  still finds the right one since Playwright searches descendants only.
- The amount div also contains the running "Closing balance" as a second
  amount — split on that label's text before parsing to avoid picking it
  up by mistake.
"""
from __future__ import annotations

import re

from playwright.sync_api import Page

from . import config

ROW_SELECTOR = "bb-transactions-wrapper .accordion-item"

_ACCOUNT_ID_RE = re.compile(r"selectedAccount=([0-9a-fA-F-]+)")


def fetch_savings_rows(page: Page) -> list[dict]:
    """Scrapes whatever transaction list is currently visible on `page`.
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

    items = page.locator(ROW_SELECTOR)
    count = items.count()

    if count == 0:
        config.ensure_output_dir()
        debug_path = config.OUTPUT_DIR / "debug_savings.html"
        debug_path.write_text(page.content(), encoding="utf-8")
        print(
            f"No rows matched selector {ROW_SELECTOR!r}. "
            f"Dumped the rendered page to {debug_path} — share it back "
            f"so the selector can be fixed."
        )
        return []

    raw_rows = []
    for i in range(count):
        item = items.nth(i)
        raw_rows.append(_extract_row(item))
    return raw_rows


def _extract_row(item) -> dict:
    date_text = item.locator('div[id^="transaction-date-"]').first.inner_text().strip()

    info_text = item.locator('div[id^="transaction-info-"]').first.inner_text().strip()
    description_text = info_text.splitlines()[0].strip() if info_text else ""

    amount_container_text = item.locator('div[id^="transaction-amount-"]').first.inner_text()
    amount_text = amount_container_text.split("Closing balance")[0].strip()

    type_span = item.locator('span[id="transaction-amount-type"]')
    dr_cr_text = type_span.first.inner_text().strip() if type_span.count() > 0 else ""

    return {
        "date_text": date_text,
        "description_text": description_text,
        "amount_text": amount_text,
        "dr_cr_text": dr_cr_text,
    }
