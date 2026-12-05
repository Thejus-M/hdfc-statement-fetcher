"""Full history from HDFC statement files: .venv/bin/python -m src.history [--offline]

HDFC shows old rows only as downloads. This logs in once and downloads:
  - each credit card: "For Financial Year ..." (every year offered) and every
    month under Past Statement, as CSV;
  - savings: Previous and Current Financial Year, as Delimited;
into output/statements/ (private). Then every file there is read
(src/statement_files.py) and saved to the transactions database. A file row
that is already saved (same account, day and amount, counted per day) is
skipped, so the rows the normal fetch read are never copied. When every
period offered was downloaded and read with no error, the account is marked
as holding its full history (txdb accounts.history_from).

--offline: no login, only read the files already in output/statements/.
Only in-app clicks after login: HDFC logs out on page.goto() and reload."""
from __future__ import annotations

import re
import sys
from collections import Counter
from contextlib import suppress
from datetime import date

from . import config, navigate, popups, statement_files, store
from .guard import dump, run_main
from .main import _rows

STATEMENTS = config.OUTPUT_DIR / "statements"
ACCOUNT_STATEMENT_TEXT = re.compile(r"^\s*Account Statement\s*$", re.I)
OFFLINE = "--offline" in sys.argv[1:]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _log(msg: str) -> None:
    print(msg, flush=True)


def _save_download(page, click, path) -> str:
    """'saved' / 'empty' (the page says no transactions) / 'none' (no file came)."""
    try:
        with page.expect_download(timeout=45000) as info:
            click()
        info.value.save_as(path)
        path.chmod(0o600)
        return "saved"
    except Exception:
        body = ""
        with suppress(Exception):
            body = page.locator("body").inner_text()
        return "empty" if re.search(r"no transactions|no records|not available", body, re.I) else "none"


def _select(page, select_id: str, label: str) -> None:
    page.locator(f"select[id^='{select_id}']").first.select_option(label=label)
    page.wait_for_timeout(600)


# --- cards --------------------------------------------------------------------------

def _card_files(page, last4: str) -> bool:
    """Downloads every statement of one card. True when nothing failed."""
    ok = True
    if not navigate.open_past_statements_tab(page):
        _log(f"card ••{last4}: Past Statements tab did not open")
        return False
    page.locator("button").filter(has_text=re.compile(r"get statement", re.I)).first.click(timeout=15000)
    page.locator("select[id^='selectedFormat']").first.wait_for(state="visible", timeout=30000)
    fmt = page.locator("select[id^='selectedFormat'] option").all_inner_texts()
    fmt_label = next((f.strip() for f in fmt if f.strip().upper() == "CSV"), None) or \
        next((f.strip() for f in fmt if "EXCEL" in f.upper()), "PDF")
    ext = ".csv" if fmt_label.upper() == "CSV" else ".xls"

    # 1. every financial year offered (radio "For Financial Year 2024-25")
    radios = page.locator("label").filter(has_text=re.compile(r"Financial Year \d{4}-\d{2}"))
    labels = [t.strip() for t in radios.all_inner_texts()]
    for label in labels:
        fy = re.search(r"(\d{4}-\d{2})", label).group(1)
        path = STATEMENTS / f"card-{last4}-FY{fy}{ext}"
        if path.exists():
            _log(f"card ••{last4} FY {fy}: already on disk")
            continue
        page.locator("label").filter(has_text=label).first.click(timeout=10000)
        page.wait_for_timeout(800)
        with suppress(Exception):
            _select(page, "selectedFormat", fmt_label)
        got = _save_download(page, lambda: page.locator("button").filter(has_text=re.compile(r"^\s*Download\s*$")).first.click(), path)
        _log(f"card ••{last4} FY {fy}: {got}")
        ok &= got in ("saved", "empty")

    # 2. every month under Past Statement (covers the months after the last full year)
    page.locator("label").filter(has_text=re.compile(r"Past Statement", re.I)).first.click(timeout=10000)
    page.wait_for_timeout(800)
    years = [y.strip() for y in page.locator("select[id^='selectedYear'] option").all_inner_texts() if y.strip()]
    today = date.today()
    for year in years:
        _select(page, "selectedYear", year)
        for m, mon in enumerate(MONTHS, 1):
            if (int(year), m) > (today.year, today.month):
                continue
            path = STATEMENTS / f"card-{last4}-{year}-{m:02d}{ext}"
            if path.exists():
                continue
            try:
                _select(page, "selectedMonth", mon)
                _select(page, "selectedFormat", fmt_label)
            except Exception:
                continue  # the month is not offered
            got = _save_download(page, lambda: page.locator("button").filter(has_text=re.compile(r"^\s*Download\s*$")).first.click(), path)
            _log(f"card ••{last4} {year}-{m:02d}: {got}")
            ok &= got in ("saved", "empty")
    return ok


# --- savings -------------------------------------------------------------------------

def _savings_files(page, last4: str) -> bool:
    navigate.goto_savings(page)
    page.locator("button").filter(has_text=ACCOUNT_STATEMENT_TEXT).first.click(timeout=15000)
    page.wait_for_timeout(3000)
    period = page.locator("select").first
    ok = True
    for label in ("Previous Financial Year", "Current Financial Year"):
        path = STATEMENTS / f"savings-{last4}-{label.split()[0].lower()}-FY-{date.today():%Y%m%d}.txt"
        if label == "Previous Financial Year":
            path = STATEMENTS / f"savings-{last4}-previous-FY.txt"
            if path.exists():
                _log(f"savings: {label}: already on disk")
                continue
        period.select_option(label=label)
        page.wait_for_timeout(3000)
        fmt = page.locator("select").nth(1)
        fmt.select_option(label="Delimited")
        page.wait_for_timeout(800)
        got = _save_download(page, lambda: page.locator("button.download-button").first.click(), path)
        _log(f"savings {label}: {got}")
        ok &= got in ("saved", "empty")
    return ok


# --- import --------------------------------------------------------------------------

def _import_file(conn, path, account_type: str, last4: str) -> int:
    raws = statement_files.read_file(path)
    rows = _rows(raws, account_type, last4)
    aid = store.ingest.ensure_account(conn, "HDFC", account_type, last4)
    # already saved: same day and amount, counted per day (two equal payments stay two)
    have = Counter((r[0], r[1]) for r in conn.execute(
        "SELECT date, amount_paise FROM transactions WHERE account_id = ?", (aid,)))
    new = []
    for r in rows:
        key = (r["date"], round(r["amount"] * 100))
        if have[key]:
            have[key] -= 1
            continue
        new.append(r)
    added = store.ingest.upsert_rows(conn, aid, new) if new else 0
    if account_type == "credit":
        store.ingest.merge_same_rows(conn, aid)
    return added


def _import_all(complete: dict[str, bool]) -> str:
    conn = store.conn()
    files = sorted(STATEMENTS.glob("*")) if STATEMENTS.exists() else []
    added: Counter = Counter()
    bad: dict[str, str] = {}
    for path in files:
        m = re.match(r"(card|savings)-(\d{4})-", path.name)
        if not m:
            continue
        kind, last4 = m.groups()
        key = f"{kind}-{last4}"
        try:
            n = _import_file(conn, path, "credit" if kind == "card" else "checking", last4)
            added[key] += n
            _log(f"{path.name}: {n} new rows")
        except Exception as exc:
            bad[key] = f"{path.name}: {exc}"
            _log(f"{path.name}: NOT read ({exc}); the file is kept for a look")
    parts = []
    for key in sorted(set(added) | set(bad) | set(complete)):
        kind, last4 = key.split("-")
        aid = store.ingest.account_id("HDFC", "credit" if kind == "card" else "checking", last4)
        part = f"{'card' if kind == 'card' else 'savings'} ••{last4}: {added[key]} new"
        if key in bad:
            part += f" (a file could not be read: {bad[key][:80]})"
        elif kind == "savings":
            # the bank offers only two financial years here; older years need Custom Date (not read yet)
            part += " (older than the previous financial year not read yet; not marked full)"
        elif complete.get(key, OFFLINE):
            first = store.ingest.mark_full_history(conn, aid)
            if first:
                part += f", full history since {date.fromisoformat(first):%d %b %Y}"
        else:
            part += " (some periods did not download; not marked full)"
        parts.append(part)
    return "HDFC history: " + ("; ".join(parts) if parts else "no statement files found") + "."


def run():
    STATEMENTS.mkdir(parents=True, exist_ok=True)
    STATEMENTS.chmod(0o700)
    complete: dict[str, bool] = {}
    if not OFFLINE:
        from playwright.sync_api import sync_playwright
        from .login import ensure_logged_in
        from . import status
        with sync_playwright() as playwright:
            browser, context, page = ensure_logged_in(playwright)
            try:
                status.write("reading-cards", "Downloading card statements…")
                navigate.goto_creditcard_list(page)
                tiles = navigate.list_creditcard_tiles(page)
                for i, tile in enumerate(tiles):
                    last4 = tile["last4"]
                    try:
                        if i:
                            navigate.goto_creditcard_list(page)
                        navigate.open_creditcard_tile(page, i)
                        complete[f"card-{last4}"] = _card_files(page, last4)
                    except Exception as exc:
                        complete[f"card-{last4}"] = False
                        _log(f"card ••{last4}: stopped ({exc!r})"[:300])
                        with suppress(Exception):
                            dump(page, config.OUTPUT_DIR, f"history-card-{last4}")
                status.write("reading-savings", "Downloading savings statements…")
                from .fetch_savings import fetch_savings_last4
                try:
                    navigate.goto_savings(page)
                    last4 = fetch_savings_last4(page)
                    complete[f"savings-{last4}"] = _savings_files(page, last4)
                except Exception as exc:
                    _log(f"savings: stopped ({exc!r})"[:300])
                    with suppress(Exception):
                        dump(page, config.OUTPUT_DIR, "history-savings")
            finally:
                with suppress(Exception):
                    navigate.logout(page)
                with suppress(Exception):
                    context.close()
                with suppress(Exception):
                    browser.close()
    message = _import_all(complete)
    conn = store.conn()
    return message, 0, store.ingest.count(conn, "HDFC")


if __name__ == "__main__":
    if OFFLINE:
        print(run()[0])
    else:
        from . import status
        run_main(run, status.write, "HDFC", config.OUTPUT_DIR)
