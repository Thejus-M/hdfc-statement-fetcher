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

from src.fetch_creditcard import CARD_NUMBER_SELECTOR
from src.fetch_creditcard import ROW_SELECTOR as CC_ROW_SELECTOR
from src.fetch_creditcard import _extract_row as extract_cc_row
from src.fetch_savings import ROW_SELECTOR as SAVINGS_ROW_SELECTOR
from src.fetch_savings import _extract_row as extract_savings_row
from src.parse_rows import normalize_row

# Trimmed-down but structurally faithful copies of the real markup
# (Backbase accordion rows for savings, div-grid rows for credit card).
SAVINGS_HTML = """
<html><body>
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
<p class="bb-custom-payment-card__number mb-0">6000 00** **** 4321</p>
<bb-overview-recent-transactions-accordion>
  <div class="bb-stack bb-text-default bb-text-medium-bold cc-statement-table-header">
    <div class="col-sm-2">Date</div><div class="col-sm-5">Details</div><div class="col-sm-4">Amount</div>
  </div>
  <div class="bb-stack bb-text-default align-items-start">
    <div class="col-sm-2 px-2"> 05 Sept 2026 </div>
    <div class="col-sm-5 px-2"><div><span> Fake Store Purchase </span></div></div>
    <div class="col-sm-4 text-end"><bb-custom-amount-ui>₹1,500.00</bb-custom-amount-ui></div>
    <div class="col-sm-1 pe-3 text-end"><img alt="debit icon" src="debit-icon.svg"></div>
  </div>
</bb-overview-recent-transactions-accordion>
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
            last4_el = page.locator(CARD_NUMBER_SELECTOR)
            digits = "".join(ch for ch in last4_el.first.inner_text() if ch.isdigit())
            rows = page.locator(CC_ROW_SELECTOR)
            assert rows.count() == 1
            cc_row = normalize_row(
                **extract_cc_row(rows.nth(0)), account_type="credit", last4=digits[-4:]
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
