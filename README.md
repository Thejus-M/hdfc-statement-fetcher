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
- The script then visits the savings/current statement page and the
  credit card statement page, scrapes each transaction table, and writes:
  - `output/hdfc_savings.csv`
  - `output/hdfc_creditcard.csv`
  - `output/hdfc_transactions.json` (combined)
- Later runs reuse the saved session and skip the QR step, unless it has
  expired (you'll be walked through scanning again).

## If a fetch finds 0 rows

The table selectors in `src/fetch_savings.py` / `src/fetch_creditcard.py`
are a best guess at HDFC's current markup. If a run reports 0 rows, it
also dumps the rendered page to `output/debug_savings.html` (or
`debug_creditcard.html`) — open that file, find the real row markup, and
adjust the `SELECTORS` dict at the top of the relevant script.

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

- Real HDFC table selectors are unverified until run against the live,
  logged-in site (see "If a fetch finds 0 rows" above).
- `last4` (last 4 digits of the account/card) isn't scraped yet — left
  blank; will be filled in once the account/card label markup is known.
- Credentials: none stored (QR login). If password-based login is ever
  needed instead, revisit secure storage (OS keyring) rather than `.env`.
- Wiring this output into the `omarchy-transactions` widget's data source
  is a separate follow-up task, not done here.
