"""Tests for the billing-cycle extraction added to fetch_creditcard.py:
- fetch_creditcard_summary() — confirmed real markup (the "Total Spent" /
  "Total Credited" summary cards above the Settled transactions table).
- fetch_creditcard_overview() — best-effort, UNVERIFIED against real
  markup (no dump of the Overview tab exists). These tests only prove
  the extraction logic fires correctly against a fixture that matches
  the *assumed* label-adjacent-text shape; they can't prove HDFC's real
  Overview tab matches that shape.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src import config
from src.fetch_creditcard import fetch_creditcard_overview, fetch_creditcard_summary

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

# Best-effort guess at Overview-tab shape — NOT confirmed real markup.
OVERVIEW_HTML = """
<html><body>
<div>Statement Date<span>15 Sept 2026</span></div>
<div>Payment Due Date<span>05 Oct 2026</span></div>
<div>Total Amount Due<span>₹14,250.60</span></div>
<div>Minimum Amount Due<span>₹712.00</span></div>
<p>Status: Unpaid</p>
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


def test_fetch_creditcard_overview_best_effort_extracts_labeled_fields(monkeypatch, tmp_path):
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

    assert overview["statement_date"] == "15 Sept 2026"
    assert overview["due_date"] == "05 Oct 2026"
    assert overview["total_due"] == "₹14,250.60"
    assert overview["minimum_due"] == "₹712.00"
    assert overview["payment_status"] == "Unpaid"
    # Always dumps the page (not just on failure) so a wrong/empty result
    # can be fixed from real markup on the first live run.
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

    assert overview["statement_date"] == ""
    assert overview["payment_status"] == ""
