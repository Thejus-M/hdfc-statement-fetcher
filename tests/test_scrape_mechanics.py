"""End-to-end proof that the Playwright scraping mechanics work, using a
local fake page instead of the real HDFC site. This is what the plan calls
'proving the mechanics' — no network, no HDFC, no AI.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import sync_playwright

from src.parse_rows import normalize_row

FAKE_PAGE = b"""
<html><body>
  <table>
    <thead><tr><th>Date</th><th>Description</th><th>Amount</th><th>Type</th></tr></thead>
    <tbody>
      <tr><td>10 Sep 2026</td><td>AMAZON PAY INDIA</td><td>1,234.56</td><td>Dr</td></tr>
      <tr><td>09 Sep 2026</td><td>SALARY CREDIT</td><td>50,000.00</td><td>Cr</td></tr>
    </tbody>
  </table>
</body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(FAKE_PAGE)

    def log_message(self, *args):
        pass  # keep test output quiet


def test_scrape_table_and_normalize():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")

            rows = page.locator("table tbody tr")
            assert rows.count() == 2

            raw = []
            for i in range(rows.count()):
                cells = rows.nth(i).locator("td")
                raw.append(
                    {
                        "date_text": cells.nth(0).inner_text(),
                        "description_text": cells.nth(1).inner_text(),
                        "amount_text": cells.nth(2).inner_text(),
                        "dr_cr_text": cells.nth(3).inner_text(),
                    }
                )
            browser.close()
    finally:
        server.shutdown()

    assert raw[0]["description_text"] == "AMAZON PAY INDIA"

    normalized = [
        normalize_row(**r, account_type="checking", last4="1234") for r in raw
    ]
    assert normalized[0]["amount"] == -1234.56
    assert normalized[0]["date"] == "2026-09-10"
    assert normalized[1]["amount"] == 50000.00
    assert normalized[1]["merchant"] == "SALARY CREDIT"
    assert all(r["bank"] == "HDFC" and r["source"] == "bank-scrape" for r in normalized)
