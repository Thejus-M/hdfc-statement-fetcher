"""Shared Playwright context: visible browser, session reused across runs.

Login is QR-code based (scan with the HDFC mobile app), so this never
handles a password. It only manages the browser/session lifecycle.
"""
from __future__ import annotations

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from . import config


def open_context(playwright: Playwright) -> tuple[BrowserContext, Page]:
    """Launches a visible Chromium browser, restoring a saved session if we
    have one. Returns (context, page) — caller is responsible for closing
    the context when done.
    """
    browser = playwright.chromium.launch(headless=False)
    storage_state = (
        str(config.SESSION_STATE_PATH) if config.SESSION_STATE_PATH.exists() else None
    )
    context = browser.new_context(storage_state=storage_state)
    page = context.new_page()
    return context, page


def save_session(context: BrowserContext) -> None:
    config.ensure_output_dir()
    context.storage_state(path=str(config.SESSION_STATE_PATH))
    print(f"Session saved to {config.SESSION_STATE_PATH}")


def click_via_js(page: Page, selector: str, *, timeout: int = 10_000) -> None:
    """Waits for `selector` to exist, then dispatches .click() directly on
    the matched DOM element via JS, bypassing real-mouse screen-coordinate
    hit-testing. HDFC's sticky header has a global-search input that can
    visually overlap nav elements (confirmed live, e.g.
    #bb-menu-header-cards-button) — a real mouse click, even Playwright's
    force=True (which still hit-tests at actual screen coordinates), can
    land on that overlapping element instead of the intended one.
    """
    page.wait_for_selector(selector, state="attached", timeout=timeout)
    page.locator(selector).first.evaluate("el => el.click()")


def looks_logged_out(page: Page) -> bool:
    """Best-effort check: are we still sitting on (or bounced back to) a
    login/auth page? Substring match, not exact-URL match — HDFC's SPA
    redirects the bare login URL to some deeper path (e.g. /retail-app/login),
    so comparing to the exact configured LOGIN_URL was always false and
    made every run think it was "already logged in" on a fresh browser.
    """
    url = page.url.lower()
    return any(keyword in url for keyword in ("login", "signin", "sign-in", "auth"))
