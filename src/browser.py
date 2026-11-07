"""Shared Playwright context: a fresh headless Chromium session per run.

Headless is what HDFC's login and data pages accept with the desktop
user-agent below, and it never opens a window on screen. The QR step has
worked headless; the post-login data pages need checking on a live run.

Login is QR-code based (scan with the HDFC mobile app), so this never
handles a password. It only manages the browser/session lifecycle.
"""
from __future__ import annotations

import os

from playwright.sync_api import Browser, BrowserContext, Page, Playwright

from .guard import install_page_guards, launch_with_install

from . import config, status


# HDFC returns 403 to Playwright's default headless user-agent, but serves the
# login page normally with a regular desktop Chrome user-agent (checked live).
_DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# HDFC_HEADED=1 shows the browser window, to watch a run or debug a page.
HEADED = os.environ.get("HDFC_HEADED") == "1"


def open_context(playwright: Playwright) -> tuple[Browser, BrowserContext, Page]:
    """Launches a headless Chromium (no window) with a fresh context. Returns
    (browser, context, page); the caller closes both."""
    # channel="chromium" is Chromium's full headless mode.
    browser = launch_with_install(lambda: playwright.chromium.launch(
        headless=not HEADED,
        channel="chromium",
        args=["--disable-blink-features=AutomationControlled"],
    ), status.write)
    context = browser.new_context(
        user_agent=_DESKTOP_USER_AGENT,
        viewport={"width": 1366, "height": 900},
        device_scale_factor=3,
    )
    page = context.new_page()
    install_page_guards(context, page)
    return browser, context, page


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
    return any(keyword in url for keyword in ("login", "signin", "sign-in", "auth", "logout"))

