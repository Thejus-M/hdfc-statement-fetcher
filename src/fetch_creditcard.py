"""Scrapes the credit card statement table. Same no-goto()/manual-click
approach as fetch_savings.py — see its docstring for why.

Real markup (confirmed from a captured, authenticated page dump — the
"Overview" page's "Recent Transactions" panel, a div-grid, not a <table>):

  <bb-overview-recent-transactions-accordion>
    ...
    <div class="bb-stack bb-text-default align-items-start">
      <div class="col-sm-2 px-2"> 11 Sept 2026 </div>
      <div class="col-sm-5 px-2"><div><span> SAMPLE MERCHANT </span></div></div>
      <div class="col-sm-4 text-end"><bb-custom-amount-ui>...₹2,472.65...</bb-custom-amount-ui></div>
      <div class="col-sm-1 pe-3 text-end">
        <img alt="debit icon" src=".../debit-icon.svg">
      </div>
    </div>

Notes:
- The header row uses the same "bb-stack bb-text-default" classes plus
  "bb-text-medium-bold cc-statement-table-header" — it lacks
  "align-items-start", so the row selector below doesn't match it.
- Debit/credit isn't a text label here, it's the icon's `alt` attribute
  ("debit icon" / "credit icon") — parse_amount() matches "debit"/"credit"
  as whole words case-insensitively, so passing the alt text straight
  through works.
- This panel only shows recent transactions (5 or so) plus a "View All
  Transactions" link — full statement history isn't scraped by this pass.
"""
from __future__ import annotations

from playwright.sync_api import Page

from . import config

ROW_SELECTOR = "bb-overview-recent-transactions-accordion .bb-stack.bb-text-default.align-items-start"
CARD_NUMBER_SELECTOR = ".bb-custom-payment-card__number"


def fetch_card_last4(page: Page) -> str:
    """Reads the masked card number shown on the Overview page, e.g.
    '6000 00** **** 2202' -> '2202'. Returns '' if not found."""
    locator = page.locator(CARD_NUMBER_SELECTOR)
    if locator.count() == 0:
        return ""
    digits = "".join(ch for ch in locator.first.inner_text() if ch.isdigit())
    return digits[-4:] if len(digits) >= 4 else ""


def fetch_creditcard_rows(page: Page) -> list[dict]:
    """Scrapes whatever credit card statement rows are currently visible
    on `page`. Caller must have already navigated there via a real in-app
    click — never page.goto() here (see fetch_savings.py docstring).
    """
    page.wait_for_timeout(1000)  # let any in-flight XHR finish rendering

    rows = page.locator(ROW_SELECTOR)
    count = rows.count()

    if count == 0:
        config.ensure_output_dir()
        debug_path = config.OUTPUT_DIR / "debug_creditcard.html"
        debug_path.write_text(page.content(), encoding="utf-8")
        print(
            f"No rows matched selector {ROW_SELECTOR!r}. "
            f"Dumped the rendered page to {debug_path} — share it back "
            f"so the selector can be fixed."
        )
        return []

    raw_rows = []
    for i in range(count):
        raw_rows.append(_extract_row(rows.nth(i)))
    return raw_rows


def _extract_row(row) -> dict:
    date_text = row.locator(".col-sm-2").first.inner_text().strip()
    description_text = row.locator(".col-sm-5").first.inner_text().strip().splitlines()[0].strip()
    amount_text = row.locator(".col-sm-4").first.inner_text().strip()

    icon = row.locator(".col-sm-1 img")
    dr_cr_text = (icon.first.get_attribute("alt") or "") if icon.count() > 0 else ""

    return {
        "date_text": date_text,
        "description_text": description_text,
        "amount_text": amount_text,
        "dr_cr_text": dr_cr_text,
    }
