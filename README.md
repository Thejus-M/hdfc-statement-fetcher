# hdfc-statement-fetcher

Fetches your HDFC Bank savings/current account statement and credit card
statement, and normalizes both into the transaction row shape used by the
[`omarchy-transactions`](../omarchy-transactions) bar widget. No AI/LLM
anywhere — parsing is plain regex/date-format logic (`src/parse_rows.py`).

## How login works

HDFC NetBanking supports QR-code login (scan with the HDFC mobile app) —
no password is typed or stored by this tool. Running the script opens a
**visible** browser; you scan the QR code yourself — that's the only
manual step. The script automatically detects when your dashboard has
loaded (polls for a dashboard element, up to 4 minutes) and continues on
its own; the session is saved to `output/session_state.json` during the
run. At the end, the script logs out of HDFC and deletes that session
file — see "Logout" below — so **every run needs a fresh QR scan**;
there's no "reuse the saved session" fast path anymore.

## Setup

Uses [`uv`](https://docs.astral.sh/uv/) for the virtualenv and package installs.

```bash
uv venv .venv
uv pip install -r requirements.txt --python .venv/bin/python
.venv/bin/playwright install chromium
cp .env.example .env   # edit HDFC_SAVINGS_ACCOUNT_ID if you use more than one account
```

Playwright ties each of its releases to one browser build, and rebuilding
the venv installs the newest playwright, so the browser in
`~/.cache/ms-playwright` goes out of date on its own. The run downloads the
build it needs when it is missing (`guard.launch_with_install`), which is
why a first fetch after an upgrade can take a few minutes; the
`playwright install` line above just does it up front.

## Run

```bash
.venv/bin/python -m src.main
```

- First run: a browser window opens on the HDFC login page. Scan the QR
  code — that's the only manual step. The script automatically detects
  login, clicks through to the savings/current statement page, scrapes
  it (walking HDFC's page-numbered pagination for older history), then
  goes to the credit card list and **fetches every card tile found
  there** — not just one (e.g. HDFC RuPay and HDFC Platinum). For each
  card it clicks "View Summary", reads that card's billing-cycle info
  from its Overview tab, then its Unbilled Transactions page, scraping
  transactions (scrolling HDFC's infinite-scroll container for older
  history) and the "Total Spent" summary, then goes back to the list for
  the next card. Finally it writes:
  - `output/hdfc_savings.csv`
  - `output/hdfc_creditcard.csv` (all cards combined, distinguished by `last4`)
  - `output/hdfc_transactions.json` (combined)
  - `output/hdfc_creditcard_overview.json` (one entry per card: billing
    cycle dates, amount due, payment status — always overwritten with
    this run's latest snapshot, not merged history)
  ...and prints a table per account (savings, then one per credit card)
  plus a billing-cycle recap under each credit card's table, with
  amounts shown in ₹.
- **How far back it fetches**: each account fetches up to `CUTOFF_DAYS`
  (90, in `src/main.py`) of history, or stops early as soon as it reaches
  a transaction already saved from a previous run — whichever comes
  first. So a first run pulls ~3 months; later runs are fast, only
  pulling what's new since last time. New rows are merged with
  previously saved ones (deduped by `rawStatementRowId`, sorted
  newest-first) — nothing already saved is ever dropped, even if it's
  now older than 90 days.
- Finally, it logs out of HDFC and deletes `output/session_state.json`
  (see "Logout" below) before the browser closes.

## Why the script never calls `page.goto()`

HDFC's NetBanking force-logs-out on any full page navigation/reload after
login — confirmed from a real captured page, which literally says:

> You are logged out because refresh/back button is disabled on NetBanking!

So nothing in this codebase ever calls `page.goto()` on an authenticated
page. Instead, `src/navigate.py` clicks the same real in-app nav links a
human would click (normal in-app navigation, which HDFC's SPA router
handles fine) to reach each statement page, then `fetch_savings.py`/
`fetch_creditcard.py` scrape whatever's on screen once navigation lands.

## Logout

`navigate.logout()` opens the user menu, clicks Logout, and confirms the
logout modal if one appears, then deletes `output/session_state.json`
(a dead session cookie file is pointless to keep once logged out). This
is the one piece of navigation in the codebase that's **not** confirmed
against a real captured dump (no dump of the user-menu/logout flow
exists) — it's best-effort, and never raises: if it doesn't work, it
dumps `output/debug_usermenu.html`, prints a warning, and the run still
completes successfully (your fetched data isn't held hostage by a
logout-selector bug). If you see that warning, inspect the dump and fix
`USER_MENU_BUTTON` / `LOGOUT_MENU_ITEM` / `LOGOUT_CONFIRM_BUTTON` in
`src/navigate.py`, the same way every other selector in this project was
fixed from a real debug dump.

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
- `test_navigate.py` — same approach for the click-navigation sequences
  in `src/navigate.py`, against a small static multi-page fixture.
- `test_incremental_fetch.py` — same approach for the pagination
  (savings) and infinite-scroll (credit card) loops that fetch older
  history, and their cutoff-date / already-seen-id stopping conditions.
  `test_navigate.py` also covers `logout()`'s happy path and its
  never-raises safety net.
- `test_creditcard_billing.py` — `fetch_creditcard_summary()` and
  `fetch_creditcard_overview()`, both confirmed real markup.

## Status / known gaps

- Confirmed working end-to-end against a real, live, logged-in HDFC
  session: login, both statement pages, row extraction, date/amount
  parsing, CSV/JSON export.
- Savings account `last4` is scraped from the masked account number
  shown on the transactions list page. Credit card `last4` (and name) is
  scraped per-card from the credit card LIST page's tiles
  (`navigate.list_creditcard_tiles()`) — it isn't present on the
  Unbilled Transactions page itself.
- **Multiple credit cards**: `navigate.list_creditcard_tiles()` /
  `open_creditcard_tile()` loop over every `<bb-credit-card-list-section>`
  tile on the card list page, not just the first — confirmed working
  end-to-end on a live run with two real cards (HDFC RuPay, HDFC
  Platinum), both correctly named and fetched. If it ever misses a card
  or opens the wrong one (e.g. a third card with different markup), it
  dumps `output/debug_cardsummary.html`; fix `CARD_TILE_CONTAINER` /
  `CARD_NAME_HEADING` / `CARD_NUMBER_SELECTOR` in `src/navigate.py` the
  same way every other selector here was fixed from a real dump.
- Credit card fetch reads each card's "Card Summary" page's "Unbilled
  Transactions" -> "Settled" tab (a real statement table, not just a
  5-row "Recent Transactions" widget), scrolling for up to 90 days of
  history or until an already-saved row is reached. The "Unsettled"
  sub-tab isn't scraped.
- **Billing-cycle info (`fetch_creditcard_overview()`)**: confirmed real
  markup from the Overview tab on both live cards — "Unbilled Amount",
  "Total Outstanding", "Upcoming Payment" (with a status badge like
  "Fully Paid"/"No Dues"), and "Last Payment: ₹X on DATE". "Unbilled
  Amount" and the Unbilled Transactions page's "Total Spent" are the
  same figure, but "Unbilled Amount" is more reliable — it always
  renders (even as ₹0.00), while "Total Spent" only appears once there's
  at least one settled transaction that cycle (confirmed: the Platinum
  card had none, and "Total Spent" was simply absent while "Unbilled
  Amount" still showed ₹0.00) — so `spent_this_cycle` in the final
  result prefers "Unbilled Amount". The block carries no date field of
  its own, only the wording "Billing cycle : 5th of every month" and
  "Due on 25th Nov" beside the amount; the real dates are worked out from
  those two strings in `txdb.ingest.bill_dates`.
  Always dumps `output/debug_overview_<last4>.html` (even on success) so
  a gap can be fixed from real markup the same way the credit-card row
  selector was fixed earlier.
- **The split behind the total (`_outstanding_summary()`)**: the Overview
  tab's second block, "Outstanding Summary", confirmed on both live
  cards — "Last Statement Amount" (the bill that has to be cleared),
  "Payments, Refunds and Other Credits (Unbilled)" (money already paid
  into the card, printed with a minus in its own `<span>`), "Purchases
  and Other Debits (Unbilled)" (this cycle's spend, i.e. next month's
  bill) and "Loans and/or unsettled transactions". They add up:
  `last statement - credits + purchases + unsettled = Total Outstanding`
  (₹4,120.00 - ₹3,610.00 + ₹0.00 + ₹0.38 = ₹510.38 on one live card).
  That last ₹0.38 is why "Upcoming Payment" (₹510.00) is short of the
  outstanding total — HDFC rounds the ask to whole rupees. The block
  ships collapsed in the DOM, so it is read with `text_content()`, not
  `inner_text()`. The widget shows these as "Pay now" and "next bill".
- **The limit (`_limits()`)**: "Available Limit" printed on the card
  visual (`p.available-limit`) and "Credit Limit Total" in its own
  accordion (`.card-detail-credit-limit`). Both cards on this account
  report the same two figures, and total minus available equals the two
  cards' outstanding added together — the limit is one shared pool, not
  one limit per card, which is why the widget shows it once for the
  section rather than once per row.
- **Running balance per row**: the savings statement prints "Closing
  balance ₹X" beside each row's amount; `_extract_row` keeps it and
  `normalize_row` parses it into the row's `balance`, so every saved
  transaction carries the balance it left behind (a credit-card row has
  none). After a successful run the fetcher reconciles those balances
  against their own amounts — consecutive rows must differ by exactly
  the amount between them, and the newest must equal the account's
  current balance — and says so in its done message when they disagree.
- Credentials: none stored (QR login). If password-based login is ever
  needed instead, revisit secure storage (OS keyring) rather than `.env`.
- Wiring this output into the `omarchy-transactions` widget's data source
  is a separate follow-up task, not done here.
- The savings navigation (`navigate.goto_savings`) clicks the top-nav
  "Accounts" link, which lands on an account tile (confirmed live:
  `/retail-app/my-accounts/list`), then clicks that tile's "Recent
  Transaction" button (a plain `<button>`, not a link) to reach the
  transactions page. Confirmed working end-to-end on a live run. With
  more than one account, there'd be one such button per tile and the
  `.first` match would need disambiguating — not needed yet with a
  single savings/current account.
