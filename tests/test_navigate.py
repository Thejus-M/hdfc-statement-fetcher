"""Tests for the automated click-navigation sequences in src/navigate.py,
using small static multi-page fixtures served locally (same pattern as
tests/test_real_markup_extraction.py) instead of real Angular routing —
plain multi-page <a href> links are enough to exercise "click, then wait
for the URL to change" logic.

IMPORTANT caveat: the savings fallback-tile selector in goto_savings() is
NOT validated against real HDFC markup here (no captured dump of that
intermediate page exists — see navigate.py's module docstring). These
tests only prove the code paths fire correctly against a fixture that
matches the *assumed* shape; they can't prove HDFC's real markup matches
that shape.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src import config, navigate


def _make_server(pages: dict) -> HTTPServer:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path, "<html><body>not found</body></html>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_goto_creditcard_single_card_clicks_through_dropdown_and_tab(monkeypatch):
    # Paths mirror the real HDFC URL shapes (not just arbitrary fixture
    # names) because navigate's page.wait_for_url() calls match on those
    # real substrings ("manage-cards/card-summary/credit-card",
    # "view-cc-summary"). Includes the card LIST -> "View Summary" ->
    # card DETAIL hop confirmed from a real captured dump.
    pages = {
        "/dashboard": """
        <html><body>
          <a id="bb-menu-header-cards-button" href="/cards-menu-open">Cards</a>
        </body></html>
        """,
        "/cards-menu-open": """
        <html><body>
          <a href="/retail-app/manage-cards/card-summary/credit-card">Credit Cards</a>
        </body></html>
        """,
        "/retail-app/manage-cards/card-summary/credit-card": """
        <html><body>
          <fake-card-tile>
            <h3>RUPAY GOLD UPI</h3>
            <div class="view-summary-link-section">
              <a href="/view-cc-summary-detail">View Summary</a>
            </div>
            <p class="bb-custom-payment-card__number">6000 00** **** 2202</p>
          </fake-card-tile>
        </body></html>
        """,
        # Both tab links present on every "page" in this fixture — in the
        # real SPA the tab bar is shared chrome regardless of which tab
        # is active; the simplified fixture mirrors that.
        "/view-cc-summary-detail": """
        <html><body>
          <a href="/view-cc-summary/overview">Overview</a>
          <a href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions">Unbilled Transactions</a>
        </body></html>
        """,
        "/view-cc-summary/overview": """
        <html><body>
          <a href="/view-cc-summary/overview">Overview</a>
          <a href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions">Unbilled Transactions</a>
        </body></html>
        """,
        "/retail-app/manage-cards/view-cc-summary/unbilled-transactions": """
        <html><body><h1>Unbilled Transactions</h1></body></html>
        """,
    }
    monkeypatch.setattr(navigate, "CARDS_MENU_BUTTON", "#bb-menu-header-cards-button")
    monkeypatch.setattr(
        navigate,
        "CREDITCARD_MENU_LINK",
        'a[href="/retail-app/manage-cards/card-summary/credit-card"]',
    )
    monkeypatch.setattr(navigate, "CARD_TILE_CONTAINER", "fake-card-tile")
    monkeypatch.setattr(navigate, "OVERVIEW_TAB_LINK", 'a[href="/view-cc-summary/overview"]')
    monkeypatch.setattr(
        navigate,
        "UNBILLED_TAB_LINK",
        'a[href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions"]',
    )

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.goto_creditcard_list(page)
            tiles = navigate.list_creditcard_tiles(page)
            assert tiles == [{"name": "RUPAY GOLD UPI", "last4": "2202"}]

            navigate.open_creditcard_tile(page, 0)
            navigate.open_overview_tab(page)
            assert page.url.endswith("/view-cc-summary/overview")

            navigate.open_unbilled_tab(page)
            assert page.url.endswith("/view-cc-summary/unbilled-transactions")
            browser.close()
    finally:
        server.shutdown()


def test_goto_creditcard_multiple_cards_opens_each_tile_in_turn(monkeypatch):
    """Covers the (unconfirmed-against-real-two-card-markup) multi-card
    loop: list_creditcard_tiles() must report both cards in order, and
    open_creditcard_tile() must open the SECOND one, not always the first.
    """
    pages = {
        "/dashboard": """
        <html><body>
          <a id="bb-menu-header-cards-button" href="/cards-menu-open">Cards</a>
        </body></html>
        """,
        "/cards-menu-open": """
        <html><body>
          <a href="/retail-app/manage-cards/card-summary/credit-card">Credit Cards</a>
        </body></html>
        """,
        "/retail-app/manage-cards/card-summary/credit-card": """
        <html><body>
          <fake-card-tile>
            <h3>HDFC RUPAY</h3>
            <div class="view-summary-link-section"><button type="button" onclick="location.href='/view-cc-summary-rupay'">View Summary</button></div>
            <p class="bb-custom-payment-card__number">6000 00** **** 2202</p>
          </fake-card-tile>
          <fake-card-tile>
            <h3>HDFC PLATINUM</h3>
            <div class="view-summary-link-section"><a href="/view-cc-summary-platinum">View Summary</a></div>
            <p class="bb-custom-payment-card__number">4321 56** **** 9999</p>
          </fake-card-tile>
        </body></html>
        """,
        "/view-cc-summary-rupay": """
        <html><body><a href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions">Unbilled Transactions</a></body></html>
        """,
        "/view-cc-summary-platinum": """
        <html><body><a href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions">Unbilled Transactions</a></body></html>
        """,
        # Real HDFC keeps the nav chrome (including the Cards button) on
        # every authenticated page via a shared SPA header — this fixture
        # page includes it too, so a second goto_creditcard_list() call
        # from here (as main.py does between cards) has something to click.
        "/retail-app/manage-cards/view-cc-summary/unbilled-transactions": """
        <html><body>
          <h1>Unbilled Transactions</h1>
          <a id="bb-menu-header-cards-button" href="/cards-menu-open">Cards</a>
        </body></html>
        """,
    }
    monkeypatch.setattr(navigate, "CARDS_MENU_BUTTON", "#bb-menu-header-cards-button")
    monkeypatch.setattr(
        navigate,
        "CREDITCARD_MENU_LINK",
        'a[href="/retail-app/manage-cards/card-summary/credit-card"]',
    )
    monkeypatch.setattr(navigate, "CARD_TILE_CONTAINER", "fake-card-tile")
    monkeypatch.setattr(
        navigate,
        "UNBILLED_TAB_LINK",
        'a[href="/retail-app/manage-cards/view-cc-summary/unbilled-transactions"]',
    )

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.goto_creditcard_list(page)
            tiles = navigate.list_creditcard_tiles(page)
            assert tiles == [
                {"name": "HDFC RUPAY", "last4": "2202"},
                {"name": "HDFC PLATINUM", "last4": "9999"},
            ]

            navigate.open_creditcard_tile(page, 1)
            navigate.open_unbilled_tab(page)
            assert page.url.endswith("/view-cc-summary/unbilled-transactions")

            # Back to the list, then open the first card.
            navigate.goto_creditcard_list(page)
            navigate.open_creditcard_tile(page, 0)
            navigate.open_unbilled_tab(page)
            assert page.url.endswith("/view-cc-summary/unbilled-transactions")

            browser.close()
    finally:
        server.shutdown()


def test_goto_savings_short_circuits_when_already_on_transactions_page(monkeypatch):
    """If clicking 'Accounts' lands directly on a URL containing
    'my-accounts/transactions' (the single-account case), no further click
    should happen."""
    pages = {
        "/dashboard": """
        <html><body><a href="/my-accounts/transactions-landing">Accounts</a></body></html>
        """,
        "/my-accounts/transactions-landing": "<html><body><h1>transactions</h1></body></html>",
    }
    monkeypatch.setattr(
        navigate, "ACCOUNTS_NAV_LINK", 'a[href="/my-accounts/transactions-landing"]'
    )

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.goto_savings(page)

            assert "my-accounts/transactions" in page.url
            browser.close()
    finally:
        server.shutdown()


def test_goto_savings_fallback_button_when_landing_on_account_tile(monkeypatch, tmp_path):
    """Covers the real-markup-confirmed fallback: clicking 'Accounts' lands
    on an account tile (/my-accounts/list), whose 'Recent Transaction'
    control is a plain <button> with no href — Angular navigates on click
    via a bound handler, which the fixture simulates with a tiny inline
    onclick (real markup confirmed from output/debug_myaccounts.html)."""
    pages = {
        "/dashboard": """
        <html><body><a href="/my-accounts-overview">Accounts</a></body></html>
        """,
        "/my-accounts-overview": """
        <html><body>
          <button class="recent-transaction-btn" onclick="location.href='/my-accounts/transactions-final'">
            Recent Transaction
          </button>
        </body></html>
        """,
        "/my-accounts/transactions-final": "<html><body><h1>transactions</h1></body></html>",
    }
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(navigate, "ACCOUNTS_NAV_LINK", 'a[href="/my-accounts-overview"]')
    monkeypatch.setattr(navigate, "RECENT_TRANSACTION_BUTTON", "button.recent-transaction-btn")

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.goto_savings(page)

            assert "my-accounts/transactions" in page.url
            browser.close()
    finally:
        server.shutdown()


def test_logout_warns_without_raising_when_user_menu_not_found(monkeypatch, tmp_path, capsys):
    """logout() is explicitly best-effort/unverified — it must never raise
    and crash a run that already successfully fetched data; it should
    just dump a debug page and warn."""
    pages = {"/dashboard": "<html><body><h1>no user menu here</h1></body></html>"}
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(navigate, "USER_MENU_BUTTON", "#no-such-user-menu")

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.logout(page)  # must not raise

            browser.close()
    finally:
        server.shutdown()

    assert "Warning" in capsys.readouterr().out
    assert (tmp_path / "debug_usermenu.html").exists()


def test_logout_happy_path_clicks_through_to_login_page(monkeypatch):
    pages = {
        "/dashboard": """
        <html><body>
          <button id="user-menu">Account</button>
          <a id="logout-item" href="/login" style="display:none">Logout</a>
          <script>
            document.getElementById('user-menu').addEventListener('click', () => {
              document.getElementById('logout-item').style.display = 'block';
            });
          </script>
        </body></html>
        """,
        "/login": "<html><body><h1>Please log in again</h1></body></html>",
    }
    monkeypatch.setattr(navigate, "USER_MENU_BUTTON", "#user-menu")
    monkeypatch.setattr(navigate, "LOGOUT_MENU_ITEM", "#logout-item")
    monkeypatch.setattr(navigate, "LOGOUT_CONFIRM_BUTTON", "#no-such-confirm-modal")

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.logout(page)

            assert "/login" in page.url
            browser.close()
    finally:
        server.shutdown()


def test_logout_real_selectors_against_confirmed_markup_shape():
    """Exercises navigate.py's actual USER_MENU_BUTTON/LOGOUT_MENU_ITEM/
    LOGOUT_CONFIRM_BUTTON constants (no monkeypatching, unlike the happy-
    path test above) against a fixture mirroring the real confirmed shape
    (output/debug_usermenu.html) that caused a real bug: a decoy menu
    item whose `data-role="logout"` attribute is wrong (its text is
    actually "Tax Services"; the real Logout item carries
    `data-role="faqs"` instead — selectors here must key off text, never
    data-role), and a confirm dialog that ng-bootstrap portals to a
    standalone <ngb-modal-window> at the end of <body> on click, fully
    detached from <bb-logout-confirm-modal> near the trigger — exactly
    what LOGOUT_CONFIRM_BUTTON used to be (wrongly) scoped to."""
    pages = {
        "/dashboard": """
        <html><body>
          <bb-user-context-menu-container>
            <div class="profile-dropdown dropdown">
              <div role="button" aria-label="User Profile Actions" id="menu-toggle">Avatar</div>
              <div id="menu" class="dropdown-menu" role="menu">
                <button role="menuitem" data-role="logout" id="decoy">Tax Services</button>
                <button role="menuitem" data-role="faqs" id="real-logout">Logout</button>
              </div>
            </div>
            <bb-logout-confirm-modal></bb-logout-confirm-modal>
          </bb-user-context-menu-container>
          <script>
            document.getElementById('menu-toggle').addEventListener('click', () => {
              document.getElementById('menu').classList.add('show');
            });
            // Wrong data-role="logout" item -- must never be clicked.
            document.getElementById('decoy').addEventListener('click', () => {
              location.href = '/wrong-decoy-clicked';
            });
            // The real Logout item (data-role="faqs", confirmed real markup's
            // own mislabeling) -- ng-bootstrap portals the confirm dialog to
            // a standalone <ngb-modal-window> appended at the end of <body>,
            // detached from <bb-logout-confirm-modal> near the trigger.
            document.getElementById('real-logout').addEventListener('click', () => {
              const modal = document.createElement('ngb-modal-window');
              modal.className = 'd-block modal';
              modal.innerHTML = '<p>Are you sure you want to logout?</p>'
                + '<button id="confirm-logout">Logout</button>'
                + '<button id="confirm-cancel">Cancel</button>';
              document.body.appendChild(modal);
              document.getElementById('confirm-logout').addEventListener('click', () => {
                location.href = '/login';
              });
            });
          </script>
        </body></html>
        """,
        "/login": "<html><body><h1>Please log in again</h1></body></html>",
        "/wrong-decoy-clicked": "<html><body><h1>clicked the wrong menu item</h1></body></html>",
    }

    server = _make_server(pages)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard")

            navigate.logout(page)

            assert "/login" in page.url
            browser.close()
    finally:
        server.shutdown()


def test_open_settled_tab_switches_from_unsettled():
    """A live run stayed on the Unsettled sub-tab and read 0 settled rows.
    open_settled_tab must click Settled (not "Unsettled", which also
    contains the word) and wait for its table."""
    page_html = """
    <html><body>
    <bb-credit-card-unbilled-tabs>
      <button id="s" onclick="show('settled')"><span>Settled</span></button>
      <button id="u" class="active" onclick="show('unsettled')"><span>Unsettled</span></button>
    </bb-credit-card-unbilled-tabs>
    <div id="area"><table aria-label="Unsettled transactions table"></table></div>
    <script>
      function show(which) {
        document.getElementById('s').classList.toggle('active', which === 'settled');
        document.getElementById('u').classList.toggle('active', which === 'unsettled');
        setTimeout(() => {
          document.getElementById('area').innerHTML = which === 'settled'
            ? '<table aria-label="Settled transactions table"><tr class="table-data-row d-md-table"><td>x</td></tr></table>'
            : '<table aria-label="Unsettled transactions table"></table>';
        }, 300);
      }
    </script>
    </body></html>
    """
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(page_html)
        navigate.open_settled_tab(page)
        assert page.locator("#s").get_attribute("class") == "active"
        assert page.locator('table[aria-label="Settled transactions table"] tr').count() == 1
        browser.close()
