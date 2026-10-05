"""Regression tests for the real HDFC markup shapes, using synthetic HTML
that mirrors the structure confirmed from live captured pages (fake
merchants/amounts — never the user's real data, which never gets
committed). Guards against future edits accidentally breaking the
selectors that were verified against the real site.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src import config
from src.fetch_creditcard import ROW_SELECTOR as CC_ROW_SELECTOR
from src.fetch_creditcard import _extract_row as extract_cc_row
from src.fetch_creditcard import fetch_creditcard_rows
from src.fetch_savings import ROW_SELECTOR as SAVINGS_ROW_SELECTOR
from src.fetch_savings import _extract_row as extract_savings_row
from src.fetch_savings import fetch_savings_last4
from src.parse_rows import normalize_row

# Trimmed-down but structurally faithful copies of the real markup
# (Backbase accordion rows for savings, div-grid rows for credit card).
SAVINGS_HTML = """
<html><body>
<bb-common-mask-account-number>
  <span role="heading" aria-level="3">**** **** **99 12</span>
</bb-common-mask-account-number>
<bb-transactions-wrapper>
  <div class="accordion-item" id="transaction_panel_0">
    <div id="transaction-date-0">05 Sept 2026</div>
    <div id="transaction-info-0">
      <div>UPI-FAKE MERCHANT-fake@okhdfc-FDRL0001111-123456789-GROCERY</div>
      <div class="bb-subheader">Ref. no. 123456789</div>
    </div>
    <span id="transaction-amount-type" class="d-none">Debit</span>
    <div id="transaction-amount-0">
      <bb-custom-amount-ui><span class="amount">₹250.00</span></bb-custom-amount-ui>
      <div class="closing-balance">Closing balance <span class="amount">₹10,000.00</span></div>
    </div>
  </div>
  <div class="accordion-item" id="transaction_panel_1">
    <div id="transaction-date-1">04 Sept 2026</div>
    <div id="transaction-info-1">
      <div>NEFT CR-SALARY-FAKE EMPLOYER</div>
    </div>
    <span id="transaction-amount-type" class="d-none">Credit</span>
    <div id="transaction-amount-1">
      <bb-custom-amount-ui><span class="amount">₹50,000.00</span></bb-custom-amount-ui>
      <div class="closing-balance">Closing balance <span class="amount">₹10,250.00</span></div>
    </div>
  </div>
</bb-transactions-wrapper>
</body></html>
"""

CREDITCARD_HTML = """
<html><body>
<table aria-label="Settled transactions table">
  <thead>
    <tr class="d-none d-md-table w-100 table-header">
      <th class="left-col"></th><th class="date-col">Date</th><th>Details</th><th class="amount-col">Amount</th><th class="right-col"></th>
    </tr>
  </thead>
  <tbody>
    <tr class="d-none d-md-table w-100 table-data-row ng-star-inserted">
      <td class="pt-3 px-3 align-top"><!----></td>
      <td class="py-3 px-2 align-top date-font"><span> 05 Sept 2026</span></td>
      <td class="py-3 px-2 align-top"><div><span bbtexttruncate=""> Fake Store Purchase </span></div></td>
      <td class="bb-text-medium-bold py-3 px-2 align-top text-end"><bb-custom-amount-ui>₹1,500.00</bb-custom-amount-ui></td>
      <td class="p-0 align-top"><img alt="debit icon" src="debit-icon.svg"></td>
    </tr>
    <!-- HDFC also renders a mobile-card duplicate of the same row with a
    totally different (single-cell) structure — the fixture includes it so
    the regression test proves ROW_SELECTOR filters it out rather than
    double-counting or choking on a cell-index mismatch. -->
    <tr class="d-table d-md-none w-100 table-data-row ng-star-inserted">
      <td class="mobile-card-cell">mobile duplicate — not a real column structure</td>
    </tr>
  </tbody>
</table>
</body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = SAVINGS_HTML if self.path == "/savings" else CREDITCARD_HTML
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *args):
        pass


def test_savings_and_creditcard_markup_extraction():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)

            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/savings")
            savings_last4 = fetch_savings_last4(page)
            items = page.locator(SAVINGS_ROW_SELECTOR)
            assert items.count() == 2
            debit = normalize_row(
                **extract_savings_row(items.nth(0)), account_type="checking", last4="1234"
            )
            credit = normalize_row(
                **extract_savings_row(items.nth(1)), account_type="checking", last4="1234"
            )
            page.close()

            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/creditcard")
            rows = page.locator(CC_ROW_SELECTOR)
            assert rows.count() == 1
            # last4 now comes from navigate.list_creditcard_tiles() (see
            # test_navigate.py), not from this page — passed in directly here.
            cc_row = normalize_row(
                **extract_cc_row(rows.nth(0)), account_type="credit", last4="4321"
            )
            page.close()
            browser.close()
    finally:
        server.shutdown()

    assert debit["date"] == "2026-09-05"
    assert debit["amount"] == -250.00
    assert debit["merchant"] == "UPI-FAKE MERCHANT-fake@okhdfc-FDRL0001111-123456789-GROCERY"

    assert credit["date"] == "2026-09-04"
    assert credit["amount"] == 50000.00

    assert cc_row["date"] == "2026-09-05"
    assert cc_row["amount"] == -1500.00
    assert cc_row["merchant"] == "Fake Store Purchase"
    assert cc_row["last4"] == "4321"

    assert savings_last4 == "9912"


def test_creditcard_wrong_page_guard(tmp_path, monkeypatch, capsys):
    """If fetch_creditcard_rows() is handed the savings page by mistake
    (e.g. the user stayed on/returned to it instead of navigating to the
    credit card page), it should say so distinctly instead of claiming
    HDFC changed its markup.
    """
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/savings")
            rows = fetch_creditcard_rows(page)
            browser.close()
    finally:
        server.shutdown()

    assert rows == []
    assert "looks like the savings" in capsys.readouterr().out
