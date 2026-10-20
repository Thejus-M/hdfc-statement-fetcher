"""Tests for fetch_savings.py/fetch_creditcard.py's incremental-fetch
behavior: walking pagination/infinite-scroll for more history, and
stopping at a cutoff date or an already-seen row id. Uses small static
fixtures served locally (same pattern as tests/test_real_markup_extraction.py).
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src.fetch_creditcard import fetch_creditcard_rows
from src.fetch_savings import fetch_savings_rows
from src.parse_rows import make_row_id

SAVINGS_PAGE_1 = """
<html><body>
<bb-transactions-wrapper>
  <div class="accordion-item" id="transaction_panel_0">
    <div id="transaction-date-0">05 Oct 2026</div>
    <div id="transaction-info-0"><div>UPI-NEWEST MERCHANT</div></div>
    <span id="transaction-amount-type" class="d-none">Debit</span>
    <div id="transaction-amount-0">
      <div class="me-2 d-inline-block debit-sign" style="background-image: url(&quot;debit-icon.svg&quot;);"> &nbsp;</div>
      <bb-custom-amount-ui>₹10.00</bb-custom-amount-ui>
    </div>
  </div>
</bb-transactions-wrapper>
<div class="mt-4 text-center"><ul class="pagination">
  <li class="page-item"><a aria-label="Next" href="/savings-page-2">Next</a></li>
</ul></div>
</body></html>
"""

SAVINGS_PAGE_2 = """
<html><body>
<bb-transactions-wrapper>
  <div class="accordion-item" id="transaction_panel_0">
    <div id="transaction-date-0">04 Oct 2026</div>
    <div id="transaction-info-0"><div>UPI-OLDER MERCHANT</div></div>
    <span id="transaction-amount-type" class="d-none">Debit</span>
    <div id="transaction-amount-0">
      <div class="me-2 d-inline-block debit-sign" style="background-image: url(&quot;debit-icon.svg&quot;);"> &nbsp;</div>
      <bb-custom-amount-ui>₹20.00</bb-custom-amount-ui>
    </div>
  </div>
</bb-transactions-wrapper>
<div class="mt-4 text-center"><ul class="pagination">
  <li class="page-item disabled"><a aria-label="Next" href="">Next</a></li>
</ul></div>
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


def test_fetch_savings_rows_follows_pagination_to_next_page():
    server = _make_server({"/savings-page-1": SAVINGS_PAGE_1, "/savings-page-2": SAVINGS_PAGE_2})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/savings-page-1")

            raw = fetch_savings_rows(page, last4="1234")

            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["UPI-NEWEST MERCHANT", "UPI-OLDER MERCHANT"]


def test_fetch_savings_rows_stops_at_cutoff_date():
    server = _make_server({"/savings-page-1": SAVINGS_PAGE_1, "/savings-page-2": SAVINGS_PAGE_2})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/savings-page-1")

            # Cutoff excludes page 2's 2026-10-04 row.
            raw = fetch_savings_rows(page, last4="1234", cutoff_date="2026-10-05")

            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["UPI-NEWEST MERCHANT"]


def test_fetch_savings_rows_stops_at_existing_id():
    server = _make_server({"/savings-page-1": SAVINGS_PAGE_1, "/savings-page-2": SAVINGS_PAGE_2})
    page2_row_id = make_row_id("04 Oct 2026", "UPI-OLDER MERCHANT", "₹20.00", "Debit", "1234")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/savings-page-1")

            raw = fetch_savings_rows(page, last4="1234", existing_ids={page2_row_id})

            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["UPI-NEWEST MERCHANT"]


CREDITCARD_SCROLL_PAGE = """
<html><body>
<table aria-label="Settled transactions table">
  <tbody id="cc-body">
    <tr class="d-none d-md-table w-100 table-data-row">
      <td></td><td class="date-font"><span>05 Oct 2026</span></td>
      <td><div><span bbtexttruncate="">Newest Purchase</span></div></td>
      <td class="text-end"><bb-custom-amount-ui>₹30.00</bb-custom-amount-ui></td>
      <td><img alt="debit icon" src="debit-icon.svg"></td>
    </tr>
  </tbody>
</table>
<div class="infinite-scroll-wrapper" style="height:50px; overflow-y:auto;">
  <div style="height:2000px;"></div>
</div>
<script>
  let scrolls = 0;
  document.querySelector('.infinite-scroll-wrapper').addEventListener('scroll', () => {
    scrolls += 1;
    if (scrolls === 1) {
      document.getElementById('cc-body').insertAdjacentHTML('beforeend', `
        <tr class="d-none d-md-table w-100 table-data-row">
          <td></td><td class="date-font"><span>04 Oct 2026</span></td>
          <td><div><span bbtexttruncate="">Older Purchase</span></div></td>
          <td class="text-end"><bb-custom-amount-ui>₹40.00</bb-custom-amount-ui></td>
          <td><img alt="debit icon" src="debit-icon.svg"></td>
        </tr>`);
    }
    // No more rows appended on subsequent scrolls -> signals end of data.
  });
</script>
</body></html>
"""


def test_fetch_creditcard_rows_scrolls_to_load_more():
    server = _make_server({"/cc": CREDITCARD_SCROLL_PAGE})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/cc")

            raw = fetch_creditcard_rows(page, last4="4321")

            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["Newest Purchase", "Older Purchase"]


def test_fetch_creditcard_rows_stops_at_cutoff_date_before_scrolling_further():
    server = _make_server({"/cc": CREDITCARD_SCROLL_PAGE})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/cc")

            raw = fetch_creditcard_rows(page, last4="4321", cutoff_date="2026-10-05")

            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["Newest Purchase"]


def _cc_raw_id(date_text, description, amount):
    return make_row_id(date_text, description, amount, "debit icon", "4321")


def test_fetch_creditcard_rows_finds_late_settled_row_below_a_saved_one():
    """Card spends settle days late but are listed by transaction date, so a
    new row (04 Oct) can sit below a row saved on an earlier run (05 Oct).
    The old "stop at the first saved row" lost it forever; within the
    overlap window saved rows are skipped instead."""
    saved = {_cc_raw_id("05 Oct 2026", "Newest Purchase", "₹30.00")}
    server = _make_server({"/cc": CREDITCARD_SCROLL_PAGE})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/cc")
            raw = fetch_creditcard_rows(page, last4="4321", existing_ids=saved, known_stop_before="2026-09-28")
            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["Older Purchase"]


def test_fetch_creditcard_rows_stops_at_saved_row_older_than_overlap():
    saved = {_cc_raw_id("04 Oct 2026", "Older Purchase", "₹40.00")}
    server = _make_server({"/cc": CREDITCARD_SCROLL_PAGE})
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/cc")
            raw = fetch_creditcard_rows(page, last4="4321", existing_ids=saved, known_stop_before="2026-10-05")
            browser.close()
    finally:
        server.shutdown()

    assert [r["description_text"] for r in raw] == ["Newest Purchase"]
