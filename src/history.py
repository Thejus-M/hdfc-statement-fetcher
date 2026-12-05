"""Full card history from HDFC's Past Statements page: bin/hdfc-history

Statement files come only by email, so nothing is downloaded. For each credit
card this opens Past Statements (/view-cc-summary/past-statements), picks each
month from the newest back to January, then the year before, and reads the
billed rows the page shows ("No transactions made in the selected month" is an
empty month). "Get Statement" (download/email) is never clicked.

Rows already saved are skipped (same day and amount, counted per day), so the
normal fetch's rows are never copied. Every new row is marked tracked: it is
old history, not new spending to send to Cashew. When every month of every
year offered was read, the card is marked as holding its full history.

The savings account's old periods are download/email only: not read here.
Only in-app clicks after login: HDFC logs out on page.goto() and reload."""
from __future__ import annotations

import re
from collections import Counter
from contextlib import suppress
from datetime import date

from playwright.sync_api import Page

from . import config, navigate, store
from .fetch_creditcard import _row_mark
from .guard import dump, run_main
from .main import _rows

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
YEAR_SELECT = "select[id^='yearDropdown']"
MONTH_SELECT = "select[id^='monthDropdown']"
EMPTY_RE = re.compile(r"no transactions made in the selected month", re.I)
_DATE_RE = re.compile(r"^\s*\d{1,2}[ /-](?:[A-Za-z]{3,9}|\d{1,2})[ /-]\d{2,4}\b")
_AMOUNT_RE = re.compile(r"\d[\d,]*\.\d{2}")


def _log(msg: str) -> None:
    print(msg, flush=True)


def month_plan(years: list[str], today: date) -> list[tuple[int, int]]:
    """(year, month) to read: years newest first, each from Dec back to Jan, no future month."""
    out = []
    for y in sorted({int(y) for y in years if y.strip().isdigit()}, reverse=True):
        for m in range(12, 0, -1):
            if (y, m) <= (today.year, today.month):
                out.append((y, m))
    return out


def _read_rows(page: Page) -> list[dict]:
    """Raw rows of the month shown: any table row with a date cell and an amount."""
    out = []
    rows = page.locator("table tr")
    for i in range(rows.count()):
        row = rows.nth(i)
        cells = row.locator("td")
        texts = [t.strip() for t in cells.all_inner_texts()]
        if len(texts) < 3:
            continue
        d = next((j for j, t in enumerate(texts) if _DATE_RE.match(t)), None)
        a = next((j for j in range(len(texts) - 1, -1, -1) if _AMOUNT_RE.search(texts[j]) and j != d), None)
        if d is None or a is None:
            continue
        rest = [j for j in range(len(texts)) if j not in (d, a) and texts[j]]
        desc_j = max(rest, key=lambda j: len(texts[j]), default=None)
        if desc_j is None:
            continue
        mark = ""
        with suppress(Exception):
            mark = _row_mark(row, cells, icon_cell=a + 1, amount_cell=a)
        if not mark and re.search(r"\bcr\b|\+", texts[a], re.I):
            mark = "Cr"
        out.append({
            "date_text": _DATE_RE.match(texts[d]).group(0).strip(),
            "description_text": texts[desc_j].splitlines()[0].strip(),
            "amount_text": texts[a],
            "dr_cr_text": mark,
        })
    return out


def _show_month(page: Page, year: int, month: int) -> str:
    """Picks the month; returns 'rows', 'empty' or 'unknown' once the page shows it."""
    page.locator(YEAR_SELECT).first.select_option(label=str(year))
    page.wait_for_timeout(500)
    page.locator(MONTH_SELECT).first.select_option(label=MONTHS[month - 1])
    heading = f"{MONTHS[month - 1]} {year}"
    for _ in range(90):  # up to 45 s: a month with many rows loads slowly
        page.wait_for_timeout(500)
        body = page.locator("body").inner_text()
        if heading in body:
            if EMPTY_RE.search(body):
                return "empty"
            if _read_rows(page):
                return "rows"
    return "unknown"


def _card_months(page: Page, last4: str) -> tuple[list[dict], bool]:
    """Raw rows of every past month of one card; True when every month was read."""
    if not navigate.open_past_statements_tab(page):
        _log(f"card ••{last4}: Past Statements tab did not open")
        return [], False
    page.locator(YEAR_SELECT).first.wait_for(state="visible", timeout=30000)
    years = [y.strip() for y in page.locator(f"{YEAR_SELECT} option").all_inner_texts()]
    plan = month_plan(years, date.today())
    _log(f"card ••{last4}: {len(plan)} months to read ({plan[-1][0]}-{plan[-1][1]:02d} to {plan[0][0]}-{plan[0][1]:02d})" if plan else f"card ••{last4}: no years listed")
    raws, complete, dumped = [], bool(plan), set()
    for year, month in plan:
        try:
            state = _show_month(page, year, month)
        except Exception as exc:
            state = f"error {exc!r}"[:120]
        rows = _read_rows(page) if state == "rows" else []
        _log(f"card ••{last4} {year}-{month:02d}: {state}, {len(rows)} rows")
        if state in ("rows", "unknown") and state not in dumped:
            # the first month with rows, and the first the reader could not read: kept to check the reader
            with suppress(Exception):
                where = dump(page, config.OUTPUT_DIR, f"history-{last4}-{year}-{month:02d}-{state}")
                _log(f"  page saved: {where}")
            dumped.add(state)
        if state not in ("rows", "empty"):
            complete = False
        raws += rows
    return raws, complete


def _save(last4: str, raws: list[dict]) -> tuple[int, int]:
    """Saves the new rows and marks them tracked. Returns (added, tracked)."""
    conn = store.conn()
    aid = store.ingest.ensure_account(conn, "HDFC", "credit", last4)
    rows = _rows(raws, "credit", last4)
    before = {r[0] for r in conn.execute("SELECT id FROM transactions WHERE account_id = ?", (aid,))}
    # already saved under another id (the page text differs): same day and amount, counted per day
    have = Counter((r[0], r[1]) for r in conn.execute(
        "SELECT date, amount_paise FROM transactions WHERE account_id = ?", (aid,)))
    new = []
    for r in rows:
        if r["id"] in before:
            continue
        key = (r["date"], round(r["amount"] * 100))
        if have[key]:
            have[key] -= 1
            continue
        new.append(r)
    if not new:
        return 0, 0
    store.ingest.upsert_rows(conn, aid, new)
    store.ingest.merge_same_rows(conn, aid)
    after = {r[0] for r in conn.execute("SELECT id FROM transactions WHERE account_id = ?", (aid,))}
    added = after - before
    return len(added), store.ingest.mark_tracked(conn, added)


def run():
    from playwright.sync_api import sync_playwright
    from . import status
    from .login import ensure_logged_in
    parts = []
    with sync_playwright() as playwright:
        browser, context, page = ensure_logged_in(playwright)
        try:
            status.write("reading-cards", "Reading past card statements…")
            navigate.goto_creditcard_list(page)
            tiles = navigate.list_creditcard_tiles(page)
            for i, tile in enumerate(tiles):
                last4 = tile["last4"]
                status.write("reading-cards", f"Past statements of ••{last4} ({i + 1} of {len(tiles)})…")
                try:
                    if i:
                        navigate.goto_creditcard_list(page)
                    navigate.open_creditcard_tile(page, i)
                    raws, complete = _card_months(page, last4)
                except Exception as exc:
                    _log(f"card ••{last4}: stopped ({exc!r})"[:300])
                    with suppress(Exception):
                        dump(page, config.OUTPUT_DIR, f"history-card-{last4}")
                    raws, complete = [], False
                added, tracked = _save(last4, raws)
                part = f"card ••{last4}: {len(raws)} rows read, {added} new ({tracked} marked tracked)"
                if complete:
                    conn = store.conn()
                    first = store.ingest.mark_full_history(conn, store.ingest.account_id("HDFC", "credit", last4))
                    if first:
                        part += f", full history since {date.fromisoformat(first):%d %b %Y}"
                else:
                    part += " (some months not read; not marked full)"
                parts.append(part)
        finally:
            with suppress(Exception):
                navigate.logout(page)
            with suppress(Exception):
                context.close()
            with suppress(Exception):
                browser.close()
    message = "HDFC history: " + "; ".join(parts) + ". Savings: older periods are email only, not read."
    return message, 0, store.ingest.count(store.conn(), "HDFC")


if __name__ == "__main__":
    from . import status
    run_main(run, status.write, "HDFC", config.OUTPUT_DIR)
