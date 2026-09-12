# hdfc-statement-fetcher

Fetches your HDFC Bank savings/current account statement and credit card
statement, and normalizes both into the transaction row shape used by the
[`omarchy-transactions`](../omarchy-transactions) bar widget. No AI/LLM
anywhere — parsing is plain regex/date-format logic (`src/parse_rows.py`).

## How login works

HDFC NetBanking supports QR-code login (scan with the HDFC mobile app) —
no password is typed or stored by this tool. Running the script opens a
**visible** browser; you scan the QR code yourself, press Enter in the
terminal once you're on your dashboard, and the session is saved to
`output/session_state.json` for reuse on later runs.

## Setup

Uses [`uv`](https://docs.astral.sh/uv/) for the virtualenv and package installs.

```bash
uv venv .venv
uv pip install -r requirements.txt --python .venv/bin/python
.venv/bin/playwright install chromium
cp .env.example .env   # edit HDFC_SAVINGS_ACCOUNT_ID if you use more than one account
```

## Run

```bash
.venv/bin/python -m src.main
```

- First run: a browser window opens on the HDFC login page. Scan the QR
  code, wait for your dashboard to load, press Enter in the terminal.
- The script then asks you to **click into** the savings/current statement
  page yourself, press Enter, then click into the credit card statement
  page and press Enter again. It never navigates those pages itself — see
  "Why the script never navigates for you" below. Once you confirm each
  page, it scrapes the transaction table and writes:
  - `output/hdfc_savings.csv`
  - `output/hdfc_creditcard.csv`
  - `output/hdfc_transactions.json` (combined)
- Later runs reuse the saved session and skip the QR step, unless it has
  expired (you'll be walked through scanning again).

## Why the script never navigates for you

HDFC's NetBanking force-logs-out on any full page navigation/reload after
login — confirmed from a real captured page, which literally says:

> You are logged out because refresh/back button is disabled on NetBanking!

So `fetch_savings.py`/`fetch_creditcard.py` never call `page.goto()` on an
authenticated page. Instead, `main.py` pauses and asks *you* to click into
each statement page yourself (normal in-app navigation, which HDFC's SPA
router handles fine), then scrapes whatever's already on screen once you
confirm. This is why the flow has two "press Enter" pauses after login,
not one.

## If a fetch finds 0 rows

The selectors in `src/fetch_savings.py` / `src/fetch_creditcard.py` are
confirmed working against a real, live, logged-in HDFC session (not a
guess). If a run still reports 0 rows, HDFC likely changed its markup —
it also dumps the rendered page to `output/debug_savings.html` (or
`debug_creditcard.html`) — open that file, find the real row markup, and
adjust `ROW_SELECTOR` / `_extract_row()` in the relevant script.

## Tests

```bash
.venv/bin/pytest tests/ -v
```

- `test_parse_rows.py` — unit tests for date/amount parsing and row
  normalization (pure logic, no browser).
- `test_scrape_mechanics.py` — spins up a local fake HTML page and runs
  the exact same Playwright scrape + normalize pipeline against it,
  proving the mechanics work end-to-end without touching HDFC.

## Status / known gaps

- Confirmed working end-to-end against a real, live, logged-in HDFC
  session: login, both statement pages, row extraction, date/amount
  parsing, CSV/JSON export.
- Credit card `last4` is scraped from the card number on the Overview
  page. Savings account `last4` is **not** scraped yet — not present on
  the transactions list page itself; left blank.
- Credit card fetch only covers the "Recent Transactions" panel on the
  Overview page (last ~5) — full statement history would need clicking
  "View All Transactions" or the "Past Statements" tab, not done yet.
- Credentials: none stored (QR login). If password-based login is ever
  needed instead, revisit secure storage (OS keyring) rather than `.env`.
- Wiring this output into the `omarchy-transactions` widget's data source
  is a separate follow-up task, not done here.
