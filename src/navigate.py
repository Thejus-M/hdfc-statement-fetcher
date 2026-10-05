"""Client-side-only navigation between HDFC NetBanking pages after login.

Never calls page.goto() — HDFC force-logs-out on any full navigation/reload
(see fetch_savings.py's module docstring for the confirmed error message).
Every function here clicks real in-app <a>/<button> elements, exactly as a
human would, and waits for Angular's SPA router (pushState-style, not a
full page load) to settle before returning.

Real markup (confirmed from captured, authenticated page dumps —
output/debug_savings.html, output/debug_creditcard.html,
output/debug_myaccounts.html, output/debug_cardsummary.html):

  <a routerlink="/my-accounts" href="/retail-app/my-accounts" ...> Accounts </a>

  Clicking "Accounts" lands on /retail-app/my-accounts/list — an account
  tile, not the transactions page directly. The tile has no <a href> at
  all; it's a plain <button> with no routerlink/href (Angular handles the
  click via a bound handler, not a real link):

    <button class="... recent-transaction-btn btn-primary btn-md btn"
            type="button"> Recent Transaction </button>

  <a id="bb-menu-header-cards-button" ngbdropdowntoggle aria-haspopup="menu"
     aria-expanded="false" ...> Cards </a>
  <a routerlink="/manage-cards/card-summary/credit-card"
     href="/retail-app/manage-cards/card-summary/credit-card" ...> Credit Cards </a>

  That lands on a card LIST page (title "Credit Cards"), one
  <bb-credit-card-list-section> per card, not any single card's detail
  view — one more click is needed, on a card tile's "View Summary" link
  (also not a real href, just javascript:void(0); Angular navigates via
  a bound click handler):

    <bb-credit-card-list-section>
      <h3 aria-label="RUPAY GOLD UPI Ending with 2202">RUPAY GOLD UPI</h3>
      <div class="... view-summary-link-section ...">
        <a href="javascript:void(0);" aria-label="... View Summary"> View Summary </a>
      </div>
      ...
      <p class="bb-custom-payment-card__number mb-0">6000 00** **** 2202</p>
      ...
    </bb-credit-card-list-section>
    <bb-credit-card-list-section> ... (one such block per card) ... </bb-credit-card-list-section>

  Only after clicking a tile's "View Summary" does that card's detail
  view (tabs: Overview / Unbilled Transactions / Past Statements) appear:

    <a href="/retail-app/manage-cards/view-cc-summary/overview" aria-posinset="1" ...> Overview </a>
    <a routerlinkactive="active" href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions"
       ...> Unbilled Transactions </a>

Notes:
- None of these nav elements have the responsive d-none/d-md-none-style
  duplication that the transaction-row markup has (that's confirmed real,
  and already handled separately in fetch_creditcard.py) — these selectors
  are each unique per card tile.
- Known gap: confirmed live only for a single card and a single savings
  account. The multi-card loop (`list_creditcard_tiles` /
  `open_creditcard_tile`) is extrapolated from that one confirmed tile's
  markup, not confirmed against a real two-card dump — same
  best-effort/iterate-from-a-debug-dump caveat as `logout()` below, not
  "confirmed from real markup" like the rest of this module. With more
  than one savings account, `goto_savings`'s "Recent Transaction" button
  would similarly need picking a specific tile instead of `.first`.
- All clicks here go through `browser.click_via_js()`, which dispatches
  the click directly on the DOM element via JS rather than a real mouse
  click at screen coordinates (see that function's docstring for why).
- `logout()` (below) is the one exception to "confirmed from real
  markup" — no captured dump of the user-menu/logout flow exists yet
  (only the custom-element names `bb-user-context-menu-container`,
  `bb-avatar-ui`, `bb-logout-confirm-modal` were seen in passing on
  other page dumps). It's best-effort and never raises; see its
  docstring.
"""
from __future__ import annotations

from playwright.sync_api import Page

from . import config
from .browser import click_via_js as _click
from .browser import looks_logged_out

ACCOUNTS_NAV_LINK = 'a[routerlink="/my-accounts"]'
RECENT_TRANSACTION_BUTTON = "button.recent-transaction-btn"
CARDS_MENU_BUTTON = "#bb-menu-header-cards-button"
CREDITCARD_MENU_LINK = 'a[routerlink="/manage-cards/card-summary/credit-card"]'
OVERVIEW_TAB_LINK = 'a[href="/retail-app/manage-cards/view-cc-summary/overview"]'
UNBILLED_TAB_LINK = 'a[href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions"]'

# One of these per card on the credit card list page — see module
# docstring's "Known gap" note; confirmed for one card, extrapolated for
# more than one.
CARD_TILE_CONTAINER = "bb-credit-card-list-section"
VIEW_SUMMARY_LINK = ".view-summary-link-section a"  # relative to a tile container
CARD_NAME_HEADING = "h3"  # relative to a tile container
CARD_NUMBER_SELECTOR = ".bb-custom-payment-card__number"  # relative to a tile container

# Best-effort only — see module docstring. Based on the custom-element
# names observed in passing (bb-user-context-menu-container,
# bb-logout-confirm-modal), not confirmed markup.
USER_MENU_BUTTON = 'bb-user-context-menu-container button, bb-user-context-menu-container [role="button"]'
LOGOUT_MENU_ITEM = 'button:has-text("Logout"), a:has-text("Logout")'
LOGOUT_CONFIRM_BUTTON = (
    'bb-logout-confirm-modal button:has-text("Logout"), '
    'bb-logout-confirm-modal button:has-text("Yes")'
)


def _dump_and_raise(page: Page, filename: str, message: str) -> None:
    config.ensure_output_dir()
    debug_path = config.OUTPUT_DIR / filename
    debug_path.write_text(page.content(), encoding="utf-8")
    raise RuntimeError(f"{message} Dumped the page to {debug_path}.")


def _dump_and_warn(page: Page, filename: str, message: str) -> None:
    config.ensure_output_dir()
    debug_path = config.OUTPUT_DIR / filename
    debug_path.write_text(page.content(), encoding="utf-8")
    print(f"Warning: {message} Dumped the page to {debug_path}.")


def goto_savings(page: Page) -> None:
    """Clicks through to the savings/current account's transaction list."""
    _click(page, ACCOUNTS_NAV_LINK)
    page.wait_for_url("**/my-accounts**", timeout=15_000)
    page.wait_for_timeout(1500)  # let Angular finish rendering the destination view

    if "my-accounts/transactions" in page.url:
        return  # already on the account-details view; its transactions tab is active by default

    # Lands on an account tile (/my-accounts/list) — click its "Recent
    # Transaction" button (a plain <button>, not a link — see module
    # docstring) to reach the transactions page.
    if page.locator(RECENT_TRANSACTION_BUTTON).count() == 0:
        _dump_and_raise(
            page,
            "debug_myaccounts.html",
            "Clicked 'Accounts' but landed on an unrecognized intermediate "
            f"page ({page.url!r}) with no {RECENT_TRANSACTION_BUTTON!r} "
            "button — inspect the dump and fix the selector in "
            "src/navigate.py:goto_savings().",
        )

    _click(page, RECENT_TRANSACTION_BUTTON)
    page.wait_for_url("**/my-accounts/transactions**", timeout=15_000)
    page.wait_for_timeout(1500)


def goto_creditcard_list(page: Page) -> None:
    """Clicks through to the credit card LIST page (one tile per card).
    Does not drill into any specific card — see `open_creditcard_tile()`.
    """
    _click(page, CARDS_MENU_BUTTON)
    _click(page, CREDITCARD_MENU_LINK)
    page.wait_for_url("**/manage-cards/card-summary/credit-card**", timeout=15_000)
    page.wait_for_timeout(1500)


def list_creditcard_tiles(page: Page) -> list[dict]:
    """From the credit card list page, returns one entry per card tile —
    {"name": <heading text, or "">, "last4": <digits, or "">} — in
    document order (the same order `open_creditcard_tile()`'s index
    refers to). Best-effort for more than one card — see module
    docstring's "Known gap" note.
    """
    tiles = page.locator(CARD_TILE_CONTAINER)
    result = []
    for i in range(tiles.count()):
        tile = tiles.nth(i)

        name_el = tile.locator(CARD_NAME_HEADING)
        name = name_el.first.inner_text().strip() if name_el.count() > 0 else ""

        last4 = ""
        number_el = tile.locator(CARD_NUMBER_SELECTOR)
        if number_el.count() > 0:
            digits = "".join(ch for ch in number_el.first.inner_text() if ch.isdigit())
            last4 = digits[-4:] if len(digits) >= 4 else ""

        result.append({"name": name, "last4": last4})
    return result


def open_creditcard_tile(page: Page, index: int) -> None:
    """From the credit card list page, drills into tile `index`'s "View
    Summary" link and lands on that card's detail view (whichever tab is
    the default — use `open_overview_tab()` / `open_unbilled_tab()` to
    reach a specific one explicitly). Caller must call
    `goto_creditcard_list()` again before opening another tile — there's
    no "back" (see fetch_savings.py docstring for why: HDFC force-logs-
    out on any back/reload).
    """
    tiles = page.locator(CARD_TILE_CONTAINER)
    if tiles.count() == 0:
        _dump_and_raise(
            page,
            "debug_cardsummary.html",
            f"open_creditcard_tile: no {CARD_TILE_CONTAINER!r} found on "
            f"{page.url!r} — inspect the dump and fix the selector in "
            "src/navigate.py.",
        )

    tile = tiles.nth(index)
    link = tile.locator(VIEW_SUMMARY_LINK)
    if link.count() == 0:
        _dump_and_raise(
            page,
            "debug_cardsummary.html",
            f"open_creditcard_tile: tile {index} has no {VIEW_SUMMARY_LINK!r} "
            "— inspect the dump and fix the selector in src/navigate.py.",
        )

    link.first.evaluate("el => el.click()")
    page.wait_for_url("**/view-cc-summary**", timeout=15_000)
    page.wait_for_timeout(1500)


def open_overview_tab(page: Page) -> None:
    """Clicks the card detail view's "Overview" tab explicitly (don't
    assume it's already active — same defensive approach as
    `open_unbilled_tab()`). Never raises: the billing-cycle info read
    from this tab (`fetch_creditcard_overview()`) is best-effort already;
    if the tab itself can't be found, that function just gets called on
    whatever tab is showing and comes back mostly empty, rather than
    failing the whole run.
    """
    if page.locator(OVERVIEW_TAB_LINK).count() == 0:
        _dump_and_warn(
            page,
            "debug_cardsummary.html",
            f"open_overview_tab: no {OVERVIEW_TAB_LINK!r} found on "
            f"{page.url!r}.",
        )
        return
    _click(page, OVERVIEW_TAB_LINK)
    page.wait_for_url("**/view-cc-summary/overview**", timeout=15_000)
    page.wait_for_timeout(1500)


def open_unbilled_tab(page: Page) -> None:
    """Clicks the card detail view's "Unbilled Transactions" tab
    explicitly (don't assume it's already active — the page may be on
    Overview, or wherever it defaults to)."""
    if page.locator(UNBILLED_TAB_LINK).count() == 0:
        _dump_and_raise(
            page,
            "debug_cardsummary.html",
            "Reached a card detail view but couldn't find the "
            f"'Unbilled Transactions' tab ({UNBILLED_TAB_LINK!r}) — "
            "inspect the dump and fix the selector in src/navigate.py.",
        )

    _click(page, UNBILLED_TAB_LINK)
    page.wait_for_url("**/view-cc-summary/unbilled-transactions**", timeout=15_000)
    page.wait_for_timeout(1500)
    # No click needed for the "Settled" sub-tab — confirmed already active.


def logout(page: Page) -> None:
    """Best-effort: opens the user menu, clicks Logout, confirms the
    logout modal if one appears. UNVERIFIED against real captured markup
    — unlike every other click in this module (see module docstring).
    Never raises: logging out is a cleanup step after a successful
    fetch, not worth failing the whole run over. If any step doesn't
    match, it dumps output/debug_usermenu.html and prints a warning so
    the selectors here can be fixed from real markup, the same way every
    other navigation step in this module was fixed.
    """
    try:
        if page.locator(USER_MENU_BUTTON).count() == 0:
            _dump_and_warn(
                page,
                "debug_usermenu.html",
                f"logout: no user-menu button found ({USER_MENU_BUTTON!r}).",
            )
            return
        _click(page, USER_MENU_BUTTON, timeout=5_000)

        if page.locator(LOGOUT_MENU_ITEM).count() == 0:
            _dump_and_warn(
                page,
                "debug_usermenu.html",
                f"logout: user menu opened but no Logout item found ({LOGOUT_MENU_ITEM!r}).",
            )
            return
        _click(page, LOGOUT_MENU_ITEM, timeout=5_000)
        page.wait_for_timeout(500)

        if page.locator(LOGOUT_CONFIRM_BUTTON).count() > 0:
            _click(page, LOGOUT_CONFIRM_BUTTON, timeout=5_000)

        page.wait_for_timeout(1500)
        if looks_logged_out(page):
            print("Logged out.")
        else:
            _dump_and_warn(
                page,
                "debug_usermenu.html",
                f"logout: clicked through but page doesn't look logged out ({page.url!r}).",
            )
    except Exception as exc:
        _dump_and_warn(page, "debug_usermenu.html", f"logout failed: {exc}")
