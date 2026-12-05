"""Full card history from HDFC's Past Statements page: bin/hdfc-history

Statement files come only by email, so nothing is downloaded. For each credit
card this opens Past Statements (/view-cc-summary/past-statements), picks each
month from the newest back to January, then the year before, and reads the
billed rows the page shows ("No transactions made in the selected month" is an
empty month). "Get Statement" (download/email) is never clicked.

Rows already saved are skipped (same day and amount, counted per day), so the
normal fetch's rows are never copied. New rows are left untracked, so the next
Cashew sync sends them. When every month of every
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


_ROWS_JS = """() => [...document.querySelectorAll('bb-card-statement-table .bb-stack:not(.cc-statement-table-header)')]
  .map(r => {
    const t = sel => (r.querySelector(sel)?.innerText || '').trim();
    const sign = r.querySelector('[class*="credit-sign"], [bbbackgroundimage*="credit"]') ? 'Cr'
               : r.querySelector('[class*="debit-sign"], [bbbackgroundimage*="debit"]') ? 'Dr' : '';
    return {date: t('.col-sm-2.ps-2'), desc: t('.col-sm-7'), amount: t('.col-sm-2.text-end'), sign};
  })"""


def _read_rows(page: Page) -> list[dict]:
    """Raw rows of the month shown. Each row of HDFC's statement table is a
    .bb-stack of divs (not a <table>): date, details, amount, debit/credit icon."""
    out = []
    for r in page.evaluate(_ROWS_JS):
        if not _DATE_RE.match(r["date"]) or not _AMOUNT_RE.search(r["amount"].replace(" ", "")):
            continue
        out.append({
            "date_text": _DATE_RE.match(r["date"]).group(0).strip(),
            "description_text": r["desc"].splitlines()[0].strip() if r["desc"] else "",
            "amount_text": r["amount"].replace("\n", "").strip(),
            "dr_cr_text": r["sign"] or ("Cr" if re.search(r"\bcr\b", r["amount"], re.I) else ""),
        })
    return out


def _one(r: dict) -> tuple:
    return (r["date_text"], r["description_text"], r["amount_text"], r["dr_cr_text"])


def _key(rows: list[dict]) -> frozenset:
    """The month's rows as a set, to see the previous month's rows shown again."""
    return frozenset(_one(r) for r in rows)


def _show_month(page: Page, year: int, month: int) -> str:
    """Picks the month; returns 'rows', 'empty' or 'unknown' once the page shows it."""
    page.locator(YEAR_SELECT).first.select_option(label=str(year))
    page.wait_for_timeout(500)
    page.locator(MONTH_SELECT).first.select_option(label=MONTHS[month - 1])
    heading = f"Billed Transactions for {MONTHS[month - 1]} {year}"
    empty_seen = 0
    for _ in range(90):  # up to 45 s; rows win over the "no transactions" note, which can show after them
        page.wait_for_timeout(500)
        body = page.locator("body").inner_text()
        if heading not in body:
            continue
        if _read_rows(page):
            page.wait_for_timeout(1500)  # let the whole list draw
            return "rows"
        if EMPTY_RE.search(body):
            empty_seen += 1
            if empty_seen >= 6:  # 3 s with the note and still no rows
                return "empty"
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
    prev: frozenset = frozenset()
    seen: set = set()  # rows read in an earlier month: never added twice
    for year, month in plan:
        try:
            state = _show_month(page, year, month)
        except Exception as exc:
            state = f"error {exc!r}"[:120]
        rows = _read_rows(page) if state == "rows" else []
        # A month with no bill keeps the previous month's rows on screen for a moment before
        # "No transactions..." shows: the same rows again are stale, not this month's.
        if rows and _key(rows) == prev:
            page.wait_for_timeout(5000)
            rows = _read_rows(page)
            if not rows or _key(rows) == prev:
                state, rows = "empty", []
        if rows:
            prev = _key(rows)
        fresh = [r for r in rows if _one(r) not in seen]
        seen.update(_one(r) for r in rows)
        rows = fresh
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
    """Saves the new rows (left untracked). Returns (added, 0)."""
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
    # left untracked: the next Cashew sync sends them (the user wants the history in Cashew too)
    return len(after - before), 0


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
                part = f"card ••{last4}: {len(raws)} rows read, {added} new (sent by the next Cashew sync)"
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
