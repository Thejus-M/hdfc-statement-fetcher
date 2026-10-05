"""Scrapes the credit card statement table. Same no-goto()/manual-click
approach as fetch_savings.py — see its docstring for why.

Real markup (confirmed from a captured, authenticated page dump of the
"Card Summary" page's "Unbilled Transactions" -> "Settled" tab — a real
<table>, not the div-grid this used to target). HDFC renders the same
rows twice for responsive layout (once as a "d-none d-md-table" desktop
<tr>, once as a "d-table d-md-none" mobile-card <tr> with a totally
different cell structure) — the selector below must pin to the desktop
variant only, or it double-counts rows and chokes on the mobile ones'
mismatched column count:

  <table aria-label="Settled transactions table">
    <tbody>
      <tr class="d-none d-md-table w-100 table-data-row ...">
        <td class="pt-3 px-3 align-top"><!----></td>                 <!-- 0: checkbox, empty -->
        <td class="py-3 px-2 align-top date-font"><span> 03 Oct 2026</span></td>  <!-- 1: date -->
        <td class="py-3 px-2 align-top">
          <div><span bbtexttruncate=""> Upi-ponni Book Stall </span></div>        <!-- 2: details -->
        </td>
        <td class="... text-end"><bb-custom-amount-ui>...₹35.00...</bb-custom-amount-ui></td>  <!-- 3: amount -->
        <td class="p-0 align-top"><img alt="debit icon" .../></td>               <!-- 4: dr/cr icon -->
      </tr>

Notes:
- Debit/credit isn't a text label here, it's the icon's `alt` attribute
  ("debit icon" / "credit icon") — parse_amount() matches "debit"/"credit"
  as whole words case-insensitively, so passing the alt text straight
  through works.
- This is the "Settled" sub-tab only (there's also an "Unsettled" one);
  not scraped here. Rows load via infinite scroll — only what's already
  rendered on screen is read, same "whatever's visible" approach as
  fetch_savings.py.
- The masked card number isn't present on this Card Summary / Unbilled
  Transactions page at all — it's read earlier, per-card, from the
  credit card LIST page's tiles (see `navigate.list_creditcard_tiles()`)
  and passed in here as `last4`, since there can be more than one card.
- Older rows load via a real infinite-scroll container (confirmed
  markup: <bb-infinite-scroll-ui> wrapping a `.infinite-scroll-wrapper`
  div with `tabindex="0"`) — scrolling that div to its bottom triggers
  Angular to append more rows; there's no page-numbered pagination here.
- Above the table, a "Total Spent" / "Total Credited" summary (confirmed
  real markup — see `fetch_creditcard_summary()`):

    <div class="card-overview ...">
      <span class="bb-subtitle info-text-color">Total Spent</span>
      <bb-custom-amount-ui>...₹14,250.60...</bb-custom-amount-ui>
    </div>

- `fetch_creditcard_overview()` reads billing-cycle info (statement/due
  date, total/minimum due, payment status) from the card's Overview tab
  — UNVERIFIED against real captured markup, unlike everything else in
  this module (no dump of the Overview tab exists). See its docstring.
"""
from __future__ import annotations

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError

from . import config
from . import fetch_savings
from .parse_rows import make_row_id, parse_date

ROW_SELECTOR = 'table[aria-label="Settled transactions table"] tr.table-data-row.d-md-table'
INFINITE_SCROLL_CONTAINER = ".infinite-scroll-wrapper"
MAX_SCROLLS = 80  # safety cap; 90 days of history is nowhere near this many scrolls

# Best-effort label text to look for on the Overview tab — see
# fetch_creditcard_overview()'s docstring. Not confirmed real markup.
_OVERVIEW_LABELS = {
    "statement_date": ["Statement Date", "Bill Generation Date", "Bill Date"],
    "due_date": ["Payment Due Date", "Due Date"],
    "total_due": ["Total Amount Due", "Total Due"],
    "minimum_due": ["Minimum Amount Due", "Minimum Due"],
}
# Longer/more specific phrases first — "Unpaid" contains "Paid" as a
# substring, so checking "Paid" first would misclassify an unpaid bill.
_PAYMENT_STATUS_WORDS = [
    "Unpaid", "Paid", "No Dues", "Overdue", "Bill Not Generated", "Bill Generated",
]


def _scroll_for_more(page: Page, before_count: int) -> bool:
    """Scrolls the infinite-scroll container to its bottom and waits for
    more rows to load. Returns False if there's no such container, or no
    new rows appeared (end of data)."""
    container = page.locator(INFINITE_SCROLL_CONTAINER)
    if container.count() == 0:
        return False

    container.first.evaluate(
        "el => { el.scrollTop = el.scrollHeight; "
        "el.dispatchEvent(new Event('scroll')); }"
    )
    try:
        page.wait_for_function(
            "([sel, before]) => document.querySelectorAll(sel).length > before",
            arg=[ROW_SELECTOR, before_count],
            timeout=5000,
        )
        return True
    except PlaywrightTimeoutError:
        return False


def fetch_creditcard_rows(
    page: Page,
    *,
    last4: str = "",
    existing_ids: set[str] | None = None,
    cutoff_date: str | None = None,
) -> list[dict]:
    """Scrapes credit card statement rows, scrolling HDFC's infinite-scroll
    container to load further rows, stopping as soon as any of these is
    true:
      - a row older than `cutoff_date` (ISO 'YYYY-MM-DD') is reached —
        rows are newest-first, so everything after it is older too;
      - a row whose id (computed the same way normalize_row() would,
        using `last4`) is already in `existing_ids` — meaning this and
        everything after it was already fetched on a previous run;
      - scrolling loads no new rows (end of data).
    Caller must have already navigated here via a real in-app click —
    never page.goto() here (see fetch_savings.py docstring).
    """
    existing_ids = existing_ids or set()
    page.wait_for_timeout(1000)  # let any in-flight XHR finish rendering

    rows = page.locator(ROW_SELECTOR)
    count = rows.count()

    if count == 0:
        config.ensure_output_dir()
        debug_path = config.OUTPUT_DIR / "debug_creditcard.html"
        debug_path.write_text(page.content(), encoding="utf-8")

        if page.locator(fetch_savings.ROW_SELECTOR).count() > 0:
            print(
                "No rows matched the credit card selector, but this looks "
                "like the savings/current account page, not the credit "
                "card page — you may still be on the wrong tab. Navigate "
                "to the credit card statement page and try again."
            )
        else:
            print(
                f"No rows matched selector {ROW_SELECTOR!r}. "
                f"Dumped the rendered page to {debug_path} — share it back "
                f"so the selector can be fixed."
            )
        return []

    all_raw: list[dict] = []
    processed = 0

    for _ in range(MAX_SCROLLS):
        rows = page.locator(ROW_SELECTOR)
        count = rows.count()

        stop = False
        for i in range(processed, count):
            raw = _extract_row(rows.nth(i))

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
            processed += 1

        if stop:
            break

        if not _scroll_for_more(page, count):
            break  # no infinite-scroll container, or no new rows loaded

    return all_raw


def fetch_creditcard_summary(page: Page) -> dict:
    """Reads the 'Total Spent' / 'Total Credited' summary cards shown
    above the Settled transactions table (confirmed real markup — see
    module docstring). Returns raw displayed text (e.g. '₹14,250.60'),
    or "" for whichever isn't found."""

    def _amount_near(label: str) -> str:
        container = page.locator(".card-overview", has_text=label)
        if container.count() == 0:
            return ""
        amt = container.first.locator("bb-custom-amount-ui")
        return amt.first.inner_text().strip() if amt.count() > 0 else ""

    return {
        "spent_this_cycle": _amount_near("Total Spent"),
        "credited_this_cycle": _amount_near("Total Credited"),
    }


def _text_near_label(page: Page, label: str) -> str:
    """Best-effort: finds an element whose text contains `label` and
    returns whatever value seems to go with it, trying two plausible
    shapes (unconfirmed which, if either, matches real HDFC markup —
    see fetch_creditcard_overview()'s docstring):
      1. label and value share one element (e.g. a label followed by a
         value in a child node) — the element's own text minus the
         label text itself.
      2. label and value are sibling elements under a shared parent
         (the shape confirmed for "Total Spent"/"Total Credited" — see
         fetch_creditcard_summary()) — the next sibling's text.
    """
    loc = page.get_by_text(label, exact=False)
    if loc.count() == 0:
        return ""
    el = loc.first

    try:
        full = el.inner_text().strip()
        remainder = full.replace(label, "", 1).strip()
        if remainder and remainder != full:
            return remainder
    except Exception:
        pass

    try:
        sibling = el.locator("xpath=following-sibling::*[1]")
        if sibling.count() > 0:
            text = sibling.first.inner_text().strip()
            if text:
                return text
    except Exception:
        pass

    return ""


def fetch_creditcard_overview(page: Page, debug_suffix: str = "") -> dict:
    """Best-effort: scrapes billing-cycle info (statement date, due date,
    total/minimum amount due, payment status) from the card's Overview
    tab. UNVERIFIED against real captured markup — unlike every other
    extraction in this module (no dump of the Overview tab exists yet).
    Never raises, and always dumps the page (not just on failure), so a
    wrong or empty result can be fixed from real markup the same way
    every other best-effort selector in this project was fixed.
    """
    config.ensure_output_dir()
    suffix = f"_{debug_suffix}" if debug_suffix else ""
    debug_path = config.OUTPUT_DIR / f"debug_overview{suffix}.html"
    debug_path.write_text(page.content(), encoding="utf-8")

    result = {key: "" for key in _OVERVIEW_LABELS}
    for key, labels in _OVERVIEW_LABELS.items():
        for label in labels:
            value = _text_near_label(page, label)
            if value:
                result[key] = value
                break

    result["payment_status"] = ""
    for word in _PAYMENT_STATUS_WORDS:
        if page.get_by_text(word, exact=False).count() > 0:
            result["payment_status"] = word
            break

    return result


def _extract_row(row) -> dict:
    cells = row.locator("td")
    date_text = cells.nth(1).inner_text().strip()
    description_text = cells.nth(2).inner_text().strip().splitlines()[0].strip()
    amount_text = cells.nth(3).inner_text().strip()

    icon = cells.nth(4).locator("img")
    dr_cr_text = (icon.first.get_attribute("alt") or "") if icon.count() > 0 else ""

    return {
        "date_text": date_text,
        "description_text": description_text,
        "amount_text": amount_text,
        "dr_cr_text": dr_cr_text,
    }
