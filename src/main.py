"""Entry point: python -m src.main

Logs in (QR scan if no valid saved session), fetches both statements —
each one walking back through pagination/infinite-scroll up to
CUTOFF_DAYS of history or until it reaches a transaction already saved
from a previous run, whichever comes first — merges with previously
saved data, writes CSV/JSON, prints both as tables, then logs out of
HDFC before closing the browser. Because logout invalidates the session
server-side, the next run will always need a fresh QR scan — there's no
point keeping the now-dead `output/session_state.json` around, so it's
deleted too.
"""
from __future__ import annotations

from datetime import date, timedelta

from playwright.sync_api import sync_playwright

from . import config, export, navigate
from .fetch_creditcard import (
    fetch_creditcard_overview,
    fetch_creditcard_rows,
    fetch_creditcard_summary,
)
from .fetch_savings import fetch_savings_last4, fetch_savings_rows
from .login import ensure_logged_in
from .parse_rows import normalize_row

CUTOFF_DAYS = 90


def run() -> None:
    cutoff_date = (date.today() - timedelta(days=CUTOFF_DAYS)).isoformat()

    existing_rows = export.load_existing()
    existing_savings = [r for r in existing_rows if r.get("accountType") == "checking"]
    existing_cc = [r for r in existing_rows if r.get("accountType") == "credit"]
    existing_savings_ids = {r["rawStatementRowId"] for r in existing_savings}
    existing_cc_ids = {r["rawStatementRowId"] for r in existing_cc}

    with sync_playwright() as playwright:
        context, page = ensure_logged_in(playwright)

        # No page.goto() past this point on an authenticated page — HDFC
        # force-logs-out on any full navigation/reload (confirmed from a
        # real captured error page: "You are logged out because
        # refresh/back button is disabled on NetBanking!"). Real in-app
        # clicks (src/navigate.py) are fine and expected; page.goto() is not.

        print("\nNavigating to savings/current account statement...")
        navigate.goto_savings(page)

        print(f"Reading savings/current statement (back to {cutoff_date} or already-seen)...")
        savings_last4 = fetch_savings_last4(page)
        savings_raw = fetch_savings_rows(
            page,
            last4=savings_last4,
            existing_ids=existing_savings_ids,
            cutoff_date=cutoff_date,
        )
        savings_new_rows = [
            normalize_row(**r, account_type="checking", last4=savings_last4)
            for r in savings_raw
        ]
        print(f"  -> {len(savings_new_rows)} new rows")

        print("\nNavigating to credit card list...")
        navigate.goto_creditcard_list(page)
        tiles = navigate.list_creditcard_tiles(page)
        if not tiles:
            raise RuntimeError("No credit card tiles found on the card list page.")
        print(f"Found {len(tiles)} credit card(s): " + ", ".join(
            f"{t['name'] or 'unnamed'} (last4 {t['last4'] or '?'})" for t in tiles
        ))

        cc_new_rows: list[dict] = []
        overviews: dict[str, dict] = {}  # last4 -> billing-cycle info
        for i, tile in enumerate(tiles):
            label = tile["name"] or f"card {i + 1}"
            print(
                f"\nReading credit card statement for {label} "
                f"(back to {cutoff_date} or already-seen)..."
            )
            navigate.open_creditcard_tile(page, i)

            navigate.open_overview_tab(page)
            overview = fetch_creditcard_overview(page, debug_suffix=tile["last4"] or str(i))

            navigate.open_unbilled_tab(page)
            summary = fetch_creditcard_summary(page)
            # "Unbilled Amount" (Overview tab) and "Total Spent" (this
            # page) are the same figure, but Unbilled Amount always
            # renders (even as ₹0.00) while Total Spent's summary card
            # only appears when there's at least one settled transaction
            # this cycle — confirmed: the Platinum card had none and
            # Total Spent was simply absent. Prefer the more reliable one.
            overview["spent_this_cycle"] = overview["unbilled_amount"] or summary["spent_this_cycle"]
            overview["credited_this_cycle"] = summary["credited_this_cycle"]
            overview["name"] = tile["name"]
            overview["last4"] = tile["last4"]
            overviews[tile["last4"]] = overview

            cc_raw = fetch_creditcard_rows(
                page,
                last4=tile["last4"],
                existing_ids=existing_cc_ids,
                cutoff_date=cutoff_date,
            )
            cc_new_rows.extend(
                normalize_row(**r, account_type="credit", last4=tile["last4"])
                for r in cc_raw
            )
            print(f"  -> {len(cc_raw)} new rows")

            if i < len(tiles) - 1:
                navigate.goto_creditcard_list(page)  # back to the list for the next card

        print("\nLogging out...")
        navigate.logout(page)

        context.close()

    if config.SESSION_STATE_PATH.exists():
        config.SESSION_STATE_PATH.unlink()

    savings_rows = export.merge_rows(existing_savings, savings_new_rows)
    cc_rows = export.merge_rows(existing_cc, cc_new_rows)

    export.write_csv(savings_rows, "hdfc_savings.csv")
    export.write_csv(cc_rows, "hdfc_creditcard.csv")
    export.write_combined_json(savings_rows + cc_rows)
    # Billing-cycle snapshot: current state, not fetch history — always
    # overwritten with this run's values, never merged with old ones.
    export.write_json(list(overviews.values()), "hdfc_creditcard_overview.json")

    export.print_table(savings_rows, "HDFC Savings/Current")

    matched_last4s = set()
    for tile in tiles:
        label = tile["name"] or f"Card …{tile['last4'] or '????'}"
        card_rows = [r for r in cc_rows if r["last4"] == tile["last4"]]
        matched_last4s.add(tile["last4"])
        export.print_table(card_rows, f"HDFC Credit Card — {label}")
        if tile["last4"] in overviews:
            export.print_card_summary(f"HDFC Credit Card — {label} (billing cycle)", overviews[tile["last4"]])

    leftover_rows = [r for r in cc_rows if r["last4"] not in matched_last4s]
    if leftover_rows:
        export.print_table(leftover_rows, "HDFC Credit Card — other")

    print(
        f"\nDone. Savings: {len(savings_rows)} rows total "
        f"({len(savings_new_rows)} new), credit card: {len(cc_rows)} rows "
        f"total ({len(cc_new_rows)} new). Logged out — next run needs a "
        "fresh QR scan."
    )


if __name__ == "__main__":
    run()
