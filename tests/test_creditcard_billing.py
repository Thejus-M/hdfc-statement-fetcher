"""Tests for the billing-cycle extraction added to fetch_creditcard.py:
- fetch_creditcard_summary() — confirmed real markup (the "Total Spent" /
  "Total Credited" summary cards above the Settled transactions table).
- fetch_creditcard_overview() — confirmed real markup, captured live from
  both the RuPay and Platinum cards' Overview tabs ("Unbilled Amount",
  "Total Outstanding", "Upcoming Payment" + status badge, "Last Payment:
  ... on ..."). Still not confirmed for every card STATE though — e.g. an
  actual overdue/nonzero "Upcoming Payment" has never been observed live,
  so whether a due date appears anywhere in that case is unknown.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src import config
from src.fetch_creditcard import (
    fetch_creditcard_overview,
    fetch_creditcard_rows,
    fetch_creditcard_summary,
)

# Trimmed-down but structurally faithful copy of the real "Total Spent" /
# "Total Credited" summary cards confirmed from a live captured dump.
SUMMARY_HTML = """
<html><body>
<div class="card-overview w-100 me-sm-3 me-0 p-3">
  <span class="bb-subtitle info-text-color">Total Spent</span>
  <bb-custom-amount-ui data-role="current-account-total-amount">
    <span class="amount">₹14,250.60</span>
  </bb-custom-amount-ui>
</div>
<div class="card-overview w-100 p-3 mt-sm-0 mt-3">
  <span class="bb-subtitle info-text-color">Total Credited</span>
  <bb-custom-amount-ui data-role="current-account-total-amount">
    <span class="amount">₹7,840.00</span>
  </bb-custom-amount-ui>
</div>
</body></html>
"""

# Trimmed-down but structurally faithful copy of the real Overview tab,
# confirmed from live captured dumps of both the RuPay and Platinum
# cards (see fetch_creditcard_overview()'s docstring).
OVERVIEW_HTML = """
<html><body>
<div class="col-12 ng-star-inserted">
  <label for="unbilled-amount" class="bb-subtitle">Unbilled Amount</label>
  <div class="bb-stack align-items-center">
    <p class="bb-stack__item"><bb-custom-amount-ui><span class="amount">₹14,250.60</span></bb-custom-amount-ui></p>
    <p><a href="javascript:void(0);">View Transactions</a></p>
  </div>
  <hr>
</div>
<div class="col-12 ng-star-inserted">
  <label for="total-outstanding-amount" class="bb-subtitle total-outstanding-label">Total Outstanding</label>
  <div class="bb-stack align-items-center">
    <p id="total-outstanding-amount"><bb-custom-amount-ui><span class="amount">₹14,250.59</span></bb-custom-amount-ui></p>
  </div>
</div>
<div class="col-12 ng-star-inserted">
  <label for="upcoming-payment-label" class="bb-subtitle total-amount-due-label"> Upcoming Payment</label>
  <span class="ms-2"><bb-badge-ui><span class="badge badge-success"> Fully Paid </span></bb-badge-ui></span>
  <p id="upcoming-payment" class="upcoming-amount"><bb-custom-amount-ui><span class="amount">₹0.00</span></bb-custom-amount-ui></p>
  <hr>
</div>
<div class="last-payment-made text-center ng-star-inserted">
  <div class="d-flex align-items-center ng-star-inserted">
    <p class="bb-subtitle mb-0">
      <span>Last Payment: </span>
      <span class="bb-text-semi-bold"><bb-custom-amount-ui><span class="amount">₹7,840.00</span></bb-custom-amount-ui></span>
      <span> on </span>
      <span class="bb-text-semi-bold"> 30th Sept 2026 </span>
    </p>
  </div>
</div>
</body></html>
"""


# Trimmed-down but structurally faithful copy of the real "no settled
# transactions" empty state, confirmed from a live captured dump (the
# Platinum card, which had none this cycle) — the table doesn't render
# at all; this info alert does instead.
NO_SETTLED_TRANSACTIONS_HTML = """
<html><body>
<bb-credit-card-unbilled-settled-transactions>
  <bb-alert-ui title="" modifier="info">
    <div class="alert-content">
      <p class="bb-text-default bb-text-semi-bold mb-0">You've got no settled transactions yet!</p>
    </div>
  </bb-alert-ui>
</bb-credit-card-unbilled-settled-transactions>
</body></html>
"""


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


def test_fetch_creditcard_summary_reads_total_spent_and_credited():
    server = _make_server({"/summary": SUMMARY_HTML})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/summary")

            summary = fetch_creditcard_summary(page)

            browser.close()
    finally:
        server.shutdown()

    assert summary["spent_this_cycle"] == "₹14,250.60"
    assert summary["credited_this_cycle"] == "₹7,840.00"


def test_fetch_creditcard_summary_missing_cards_returns_empty_strings():
    server = _make_server({"/empty": "<html><body><h1>nothing here</h1></body></html>"})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/empty")

            summary = fetch_creditcard_summary(page)

            browser.close()
    finally:
        server.shutdown()

    assert summary == {"spent_this_cycle": "", "credited_this_cycle": ""}


def test_fetch_creditcard_overview_extracts_confirmed_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)

    server = _make_server({"/overview": OVERVIEW_HTML})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/overview")

            overview = fetch_creditcard_overview(page, debug_suffix="1234")

            browser.close()
    finally:
        server.shutdown()

    assert overview["unbilled_amount"] == "₹14,250.60"
    assert overview["total_outstanding"] == "₹14,250.59"
    assert overview["upcoming_payment_due"] == "₹0.00"
    assert overview["payment_status"] == "Fully Paid"
    assert overview["last_payment_amount"] == "₹7,840.00"
    assert overview["last_payment_date"] == "30th Sept 2026"
    # Always dumps the page (not just on failure) so a gap can be fixed
    # from real markup, the same way this function's fields were fixed
    # from a live run's dump in the first place.
    assert (tmp_path / "debug_overview_1234.html").exists()


def test_fetch_creditcard_overview_never_raises_on_empty_page(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)

    server = _make_server({"/blank": "<html><body><h1>nothing here</h1></body></html>"})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/blank")

            overview = fetch_creditcard_overview(page)  # must not raise

            browser.close()
    finally:
        server.shutdown()

    assert overview["unbilled_amount"] == ""
    assert overview["payment_status"] == ""
    assert overview["last_payment_amount"] == ""


def test_fetch_creditcard_rows_no_settled_transactions_is_not_an_error(tmp_path, monkeypatch, capsys):
    """A card with nothing settled this cycle must return [] quietly —
    not the "share it back so the selector can be fixed" warning (that's
    for an actual markup mismatch), and must not dump debug_creditcard.html
    for what is a normal, expected empty state."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)

    server = _make_server({"/empty-settled": NO_SETTLED_TRANSACTIONS_HTML})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/empty-settled")

            rows = fetch_creditcard_rows(page)

            browser.close()
    finally:
        server.shutdown()

    assert rows == []
    assert not (tmp_path / "debug_creditcard.html").exists()
    assert "no settled transactions" in capsys.readouterr().out.lower()
