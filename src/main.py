"""Entry point: python -m src.main

Logs in (QR scan if no valid saved session), fetches both statements,
normalizes rows, writes CSV/JSON, prints a row count per account.
"""
from __future__ import annotations

from playwright.sync_api import sync_playwright

from . import config, export
from .fetch_creditcard import fetch_card_last4, fetch_creditcard_rows
from .fetch_savings import fetch_savings_rows
from .login import ensure_logged_in
from .parse_rows import normalize_row


def run() -> None:
    with sync_playwright() as playwright:
        context, page = ensure_logged_in(playwright)

        # No page.goto() past this point on an authenticated page — HDFC
        # force-logs-out on any full navigation/reload (confirmed from a
        # real captured error page: "You are logged out because
        # refresh/back button is disabled on NetBanking!"). So every page
        # change has to be a real click the user makes themselves, inside
        # the already-open, already-logged-in browser.

        print()
        print("Click into your Savings/Current Account statement page now")
        print(f"(the transaction list should be visible — around {config.SAVINGS_URL}).")
        input("Press Enter once it's on screen... ")

        # TODO: savings account last4 isn't scraped yet — not found on the
        # transactions list page; would need a different page/selector.
        print("\nReading savings/current statement...")
        savings_raw = fetch_savings_rows(page)
        savings_rows = [
            normalize_row(**r, account_type="checking", last4="") for r in savings_raw
        ]
        print(f"  -> {len(savings_rows)} rows")

        print()
        print(f"Now click into your Credit Card statement page (around {config.CREDITCARD_URL}).")
        input("Press Enter once it's on screen... ")

        print("\nReading credit card statement...")
        cc_last4 = fetch_card_last4(page)
        cc_raw = fetch_creditcard_rows(page)
        cc_rows = [
            normalize_row(**r, account_type="credit", last4=cc_last4) for r in cc_raw
        ]
        print(f"  -> {len(cc_rows)} rows")

        context.close()

    export.write_csv(savings_rows, "hdfc_savings.csv")
    export.write_csv(cc_rows, "hdfc_creditcard.csv")
    export.write_combined_json(savings_rows + cc_rows)

    print(f"\nDone. Savings: {len(savings_rows)} rows, credit card: {len(cc_rows)} rows.")


if __name__ == "__main__":
    run()
