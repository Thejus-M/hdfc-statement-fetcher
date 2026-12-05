"""End-of-run snapshot: saves page dumps (HTML + screenshot, via guard.dump)
of pages the fetcher does not read yet, so a reader can be built later.

Runs after all data is read and before logout. It never raises and never
touches the run's data: every step is wrapped, failures are logged, and
`take()` returns a short note. It never uses back/reload (HDFC logs out on
those); every page is reached through the menus.

Selectors: the deposits menu (#bb-menu-header-deposits-button), the Fixed
Deposit link (href /retail-app/deposits/fixed-deposits) and the savings
"Account Statement" button are seen in saved HTML. The FD detail links and
the statement date picker are guessed (text/role based).
"""
from __future__ import annotations

import os
import re

from playwright.sync_api import Page

from . import config, navigate
from .guard import dump, first_line

KEEP = 80  # the debug folder keeps the newest KEEP dumps (html + png pairs)
MAX_FDS = 10

DEPOSITS_MENU_BUTTON = "#bb-menu-header-deposits-button"
FD_MENU_LINK = 'a[href="/retail-app/deposits/fixed-deposits"]'
FD_DETAIL_TEXT = re.compile(r"view\s*details|details|view\s*summary", re.I)
ACCOUNT_STATEMENT_TEXT = re.compile(r"^\s*Account Statement\s*$", re.I)
DATE_PICKER = ('input[type="date"], input[placeholder*="date" i], input[formcontrolname*="date" i], '
               'button[aria-label*="calendar" i], button[aria-label*="date" i], .bb-input-datepicker input')


def _snap(page: Page, step: str) -> str:
    config.ensure_output_dir()
    return dump(page, config.OUTPUT_DIR, f"snapshot-{step}", keep=KEEP)


def _click(locator, page: Page, wait_ms: int = 2000) -> None:
    locator.scroll_into_view_if_needed(timeout=5000)
    locator.click(timeout=10_000)
    page.wait_for_timeout(wait_ms)


def _cards(page: Page, notes: list[str]) -> None:
    if os.environ.get("HDFC_DEBUG_DUMPS") == "1":
        notes.append("cards: past statements already dumped by the run")
        return
    navigate.goto_creditcard_list(page)
    tiles = navigate.list_creditcard_tiles(page)
    done = 0
    for i, tile in enumerate(tiles):
        try:
            if i:
                navigate.goto_creditcard_list(page)
            navigate.open_creditcard_tile(page, i)
            if navigate.open_past_statements_tab(page):
                last4 = tile.get('last4') or i
                _snap(page, f"past-statements-{last4}")
                _past_month_probe(page, last4, notes)
                done += 1
        except Exception as exc:
            notes.append(f"card {i}: {first_line(exc, 80)}")
    notes.append(f"cards: {done}/{len(tiles)} past statements")


def _past_month_probe(page: Page, last4, notes: list[str]) -> None:
    """Lists the year and month choices of Past Statements, then opens the
    oldest month with rows it can find (one dump), to learn how far back the
    card's statements go and how the billed rows look."""
    try:
        selects = page.locator("select")
        opts = []
        for i in range(selects.count()):
            opts.append([t.strip() for t in selects.nth(i).locator("option").all_inner_texts() if t.strip()])
        print(f"Card {last4} past-statement choices: {opts}", flush=True)
        years = next((o for o in opts if o and all(re.fullmatch(r"\d{4}", y) for y in o)), [])
        if not years:
            notes.append(f"card {last4}: year list not found ({len(opts)} selects)")
            return
        notes.append(f"card {last4}: years {years[-1]}..{years[0]}")
        year_sel = next(selects.nth(i) for i in range(selects.count()) if opts[i] == years)
        year_sel.select_option(label=min(years))
        page.wait_for_timeout(1500)
        get = page.locator("button").filter(has_text=re.compile(r"get statement", re.I)).first
        _click(get, page, 5000)
        _snap(page, f"past-{last4}-{min(years)}")
    except Exception as exc:
        notes.append(f"card {last4} past probe: {first_line(exc, 80)}")


def _open_fd_list(page: Page) -> None:
    _click(page.locator(DEPOSITS_MENU_BUTTON).first, page, 800)
    _click(page.locator(FD_MENU_LINK).first, page, 3000)


def _deposits(page: Page, notes: list[str]) -> None:
    _open_fd_list(page)
    _snap(page, "fixed-deposits")
    details = page.locator("a, button").filter(has_text=FD_DETAIL_TEXT)
    count = min(details.count(), MAX_FDS)
    done = 0
    for i in range(count):
        try:
            if i:
                _open_fd_list(page)
                details = page.locator("a, button").filter(has_text=FD_DETAIL_TEXT)
            if details.count() <= i:
                break
            _click(details.nth(i), page, 3000)
            _snap(page, f"fd-detail-{i}")
            done += 1
        except Exception as exc:
            notes.append(f"fd {i}: {first_line(exc, 80)}")
    notes.append(f"deposits: list + {done}/{count} details")


def _statement_picker(page: Page, notes: list[str]) -> None:
    navigate.goto_savings(page)
    button = page.locator("button").filter(has_text=ACCOUNT_STATEMENT_TEXT)
    if button.count() == 0:
        _snap(page, "savings-no-statement-button")
        notes.append("statement: no Account Statement button")
        return
    _click(button.first, page, 3000)
    _snap(page, "savings-statement")
    # The period list: what each non-recent option shows (rows on the page, or only download/email).
    period = page.locator("select[data-role='dropdown'], select").first
    try:
        labels = [t.strip() for t in period.locator("option").all_inner_texts() if t.strip()]
        notes.append("periods: " + ", ".join(labels))
        print("Savings statement periods: " + " | ".join(labels), flush=True)
        for label in ("Previous Financial Year", "Custom Date"):
            if label in labels:
                period.select_option(label=label)
                page.wait_for_timeout(4000)
                _snap(page, "savings-" + label.lower().replace(" ", "-"))
                buttons = [b.strip() for b in page.locator("button").all_inner_texts() if b.strip()][:40]
                print(f"After '{label}': buttons: " + " | ".join(buttons), flush=True)
        # Custom Date: open the From Date calendar to see how far back it goes
        frm = page.locator("input[placeholder='From Date']").first
        if frm.count() and frm.is_enabled():
            _click(frm, page, 1500)
            _snap(page, "savings-custom-from-calendar")
            for sel in ("select[title*='year' i]", "select[aria-label*='year' i]"):
                years = page.locator(sel)
                if years.count():
                    ys = [y.strip() for y in years.first.locator("option").all_inner_texts()]
                    print("Custom Date years offered: " + ", ".join(ys), flush=True)
                    notes.append(f"custom years {ys[0] if ys else '?'}..{ys[-1] if ys else '?'}")
                    break
            page.keyboard.press("Escape")
    except Exception as exc:
        notes.append(f"periods: {first_line(exc, 80)}")
    picker = page.locator(DATE_PICKER)
    if picker.count() == 0:
        notes.append("statement: page dumped, no date picker found")
        return
    _click(picker.first, page, 1500)
    _snap(page, "savings-statement-datepicker")
    notes.append("statement: date picker dumped")
    page.keyboard.press("Escape")


def take(page: Page) -> str:
    """Saves the snapshot dumps. Never raises; returns a short note."""
    notes: list[str] = []
    for name, step in (("cards", _cards), ("deposits", _deposits), ("statement", _statement_picker)):
        try:
            step(page, notes)
        except Exception as exc:
            notes.append(f"{name} failed: {first_line(exc, 80)}")
            try:
                _snap(page, f"{name}-failed")
            except Exception:
                pass
    note = "snapshot: " + "; ".join(notes)
    print(note, flush=True)
    return note
