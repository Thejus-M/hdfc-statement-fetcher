"""Interactive QR-code login. Run standalone (`python -m src.login`) to
(re)establish a session, or import `ensure_logged_in` from the fetch scripts.
"""
from __future__ import annotations

from playwright.sync_api import BrowserContext, Page, Playwright, sync_playwright

from . import browser as browser_mod
from . import config


def ensure_logged_in(playwright: Playwright) -> tuple[BrowserContext, Page]:
    """Opens a session (reusing a saved one if present). Always does the
    interactive QR wait on a brand-new session (no saved state yet) —
    the URL heuristic alone isn't trusted for that case, since a fresh
    unauthenticated browser landing anywhere unexpected must not be
    mistaken for "already logged in". Only skips the wait when a saved
    session exists AND the page doesn't look like a login page.
    """
    is_fresh_session = not config.SESSION_STATE_PATH.exists()
    context, page = browser_mod.open_context(playwright)
    page.goto(config.LOGIN_URL)
    page.wait_for_timeout(3000)  # let the SPA render (QR code, or dashboard if session is valid)

    # Best-effort: HDFC's real login page (confirmed from a captured debug
    # dump) has a plain #username field (aria-label "Enter Customer ID/User
    # ID"). Not required for QR login, but harmless to fill if provided.
    if config.CUSTOMER_ID:
        try:
            page.locator("#username").fill(config.CUSTOMER_ID, timeout=3000)
        except Exception:
            pass

    if is_fresh_session or browser_mod.looks_logged_out(page):
        _interactive_qr_login(page)
        browser_mod.save_session(context)
    else:
        print("Reused saved session — already logged in.")

    return context, page


def _interactive_qr_login(page: Page) -> None:
    print()
    print("=" * 60)
    print("Scan the QR code in the browser window with your HDFC mobile app.")
    print("Once you're on your HDFC dashboard, come back here and press Enter.")
    print("=" * 60)
    input("Press Enter once logged in... ")

    if browser_mod.looks_logged_out(page):
        print(
            "Warning: the page still looks like the login page. "
            "Continuing anyway — if the next step fails, re-run and make "
            "sure the dashboard fully loaded before pressing Enter."
        )


def main() -> None:
    with sync_playwright() as playwright:
        context, page = ensure_logged_in(playwright)
        print(f"Logged in. Current URL: {page.url}")
        context.close()


if __name__ == "__main__":
    main()
