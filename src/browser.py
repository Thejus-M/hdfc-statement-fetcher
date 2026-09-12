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


def looks_logged_out(page: Page) -> bool:
    """Best-effort check: are we still sitting on (or bounced back to) the
    login page? Used to warn the caller rather than silently scrape an
    empty/login page.
    """
    current = page.url.rstrip("/")
    login = config.LOGIN_URL.rstrip("/")
    return current == login
