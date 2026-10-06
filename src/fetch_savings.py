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
        <div class="me-2 d-inline-block credit-sign"
             style="background-image: url(&quot;assets/.../credit-icon.svg&quot;);"> &nbsp;</div>
        <bb-custom-amount-ui>...₹129.00...</bb-custom-amount-ui>
        <div class="closing-balance">Closing balance ...₹16,517.54...</div>
      </div>
    </div>

Notes:
- CONFIRMED BUG, now worked around: the hidden `<span
  id="transaction-amount-type" class="d-none">` is NOT a reliable Dr/Cr
  signal — in two separate real captured dumps it read "Debit" on every
  single row, including rows an actually-visible icon on the same page
  (see below) shows as a credit. It isn't scraper misreading it
  (confirmed: both `.inner_text()` and `.text_content()` return the same
  literal "Debit" string for it — the markup itself always says that),
  it's dead/unbound Angular markup on HDFC's own page. Never used for
  direction any more — see `_extract_row()`.
- The REAL, correctly-varying Dr/Cr signal lives on the little icon next
  to the amount instead: a `<div class="... credit-sign">` or `<div
  class="... debit-sign">`, whose `background-image` also points at
  `credit-icon.svg`/`debit-icon.svg` — same two-icon-class idiom
  `fetch_creditcard.py` already reads correctly for credit cards (that
  one's `<img alt="debit icon">`), confirming this was the right kind of
  signal to use all along, just in the wrong place for savings rows.
- The date/info/amount ids are numbered per row, but the dead Debit/
  Credit `<span>` (and, confirmed the same way, the credit-sign/
  debit-sign div) reuses the same literal id/class pattern on every row
  (an Angular templating quirk) — scoping the locator to each row
  element still finds the right one since Playwright searches
  descendants only.
- The amount div also contains the running "Closing balance" as a second
  amount — split on that label's text before parsing to avoid picking it
  up by mistake.
- Older history lives behind real page-numbered pagination (confirmed
  real markup: <ngb-pagination>, "Showing 1 - 10 of 20 Transactions"),
  not infinite scroll. The "Next" page-link is a plain <a href=""> whose
  Angular (click) handler changes pages without a real navigation —
  <li class="page-item disabled"> wraps it once there's no next page.
"""
from __future__ import annotations

import re

from playwright.sync_api import Page

from . import config
from .browser import click_via_js
from .parse_rows import make_row_id, parse_date

ROW_SELECTOR = "bb-transactions-wrapper .accordion-item"
ACCOUNT_NUMBER_SELECTOR = "bb-common-mask-account-number span[role='heading']"
NEXT_PAGE_LINK = 'li.page-item:not(.disabled) a[aria-label="Next"]'
MAX_PAGES = 60  # safety cap; 90 days of history is nowhere near this many pages

_ACCOUNT_ID_RE = re.compile(r"selectedAccount=([0-9a-fA-F-]+)")


_BALANCE_LABEL = "Closing balance"
_BALANCE_RE = re.compile(r"[\d,]+\.?\d*")


def fetch_savings_balance(page: Page) -> float | None:
    """Reads the current account balance off the most recent transaction
    row's "Closing balance" figure (see this module's docstring for the
    real markup — it's the second amount inside the same
    transaction-amount-N div the transaction amount itself comes from).
    Returns None if there are no rows, or the label isn't present (e.g.
    HDFC changes the markup, or an account with zero transaction history
    — unconfirmed whether it ever omits this label on a real account).
    Only reads whatever page is already showing — no pagination walk, the
    first (newest) row's balance is always the current one."""
    items = page.locator(ROW_SELECTOR)
    if items.count() == 0:
        return None
    amount_container_text = items.first.locator('div[id^="transaction-amount-"]').first.inner_text()
    if _BALANCE_LABEL not in amount_container_text:
        return None
    balance_text = amount_container_text.split(_BALANCE_LABEL, 1)[1]
    match = _BALANCE_RE.search(balance_text)
    if not match:
        return None
    return float(match.group().replace(",", ""))


def fetch_savings_last4(page: Page) -> str:
    """Reads the masked account number shown on the transactions page, e.g.
    '**** **** **11 01' -> '1101'. Returns '' if not found."""
    locator = page.locator(ACCOUNT_NUMBER_SELECTOR)
    if locator.count() == 0:
        return ""
    digits = "".join(ch for ch in locator.first.inner_text() if ch.isdigit())
    return digits[-4:] if len(digits) >= 4 else ""


def fetch_savings_rows(
    page: Page,
    *,
    last4: str = "",
    existing_ids: set[str] | None = None,
    cutoff_date: str | None = None,
) -> list[dict]:
    """Scrapes the transaction list starting on whatever page is currently
    visible, then walks forward through HDFC's page-numbered pagination
    collecting further pages, stopping as soon as any of these is true:
      - a row older than `cutoff_date` (ISO 'YYYY-MM-DD') is reached —
        rows are newest-first, so everything after it is older too;
      - a row whose id (computed the same way normalize_row() would,
        using `last4`) is already in `existing_ids` — meaning this and
        everything after it was already fetched on a previous run;
      - there's no next page.
    Caller must have already navigated here via a real in-app click.
    """
    existing_ids = existing_ids or set()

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

    all_raw: list[dict] = []

    for _ in range(MAX_PAGES):
        page.wait_for_timeout(1000)  # let any in-flight XHR finish rendering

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
            break

        stop = False
        for i in range(count):
            raw = _extract_row(items.nth(i))

            try:
                date_iso = parse_date(raw["date_text"])
            except ValueError:
                date_iso = None
            if cutoff_date and date_iso and date_iso < cutoff_date:
                stop = True
                break

            row_id = make_row_id(
                raw["date_text"], raw["description_text"], raw["amount_text"],
                raw["dr_cr_text"], last4,
            )
            if row_id in existing_ids:
                stop = True
                break

            all_raw.append(raw)

        if stop:
            break

        next_link = page.locator(NEXT_PAGE_LINK)
        if next_link.count() == 0:
            break  # no more pages

        click_via_js(page, NEXT_PAGE_LINK)
        page.wait_for_timeout(500)

    return all_raw


def _extract_row(item) -> dict:
    date_text = item.locator('div[id^="transaction-date-"]').first.inner_text().strip()

    info_text = item.locator('div[id^="transaction-info-"]').first.inner_text().strip()
    description_text = info_text.splitlines()[0].strip() if info_text else ""

    amount_container_text = item.locator('div[id^="transaction-amount-"]').first.inner_text()
    amount_text = amount_container_text.split("Closing balance")[0].strip()

    # The hidden `transaction-amount-type` span is NOT used — confirmed
    # from two real captured dumps that it reads the literal string
    # "Debit" on every single row regardless of actual direction (see
    # module docstring). The real signal is the credit-sign/debit-sign
    # icon rendered right next to the amount, which varies correctly per
    # row in both dumps — same credit-icon.svg/debit-icon.svg idiom
    # fetch_creditcard.py already reads correctly via its `<img alt="...
    # icon">`, just via a CSS class here instead of an alt attribute.
    sign_icon = item.locator(
        'div[id^="transaction-amount-"] .credit-sign, '
        'div[id^="transaction-amount-"] .debit-sign'
    )
    if sign_icon.count() > 0:
        icon_class = sign_icon.first.get_attribute("class") or ""
        dr_cr_text = "Credit" if "credit-sign" in icon_class else "Debit"
    else:
        dr_cr_text = ""

    return {
        "date_text": date_text,
        "description_text": description_text,
        "amount_text": amount_text,
        "dr_cr_text": dr_cr_text,
    }
