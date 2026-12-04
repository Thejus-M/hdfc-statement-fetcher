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
                _snap(page, f"past-statements-{tile.get('last4') or i}")
                done += 1
        except Exception as exc:
            notes.append(f"card {i}: {first_line(exc, 80)}")
    notes.append(f"cards: {done}/{len(tiles)} past statements")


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
