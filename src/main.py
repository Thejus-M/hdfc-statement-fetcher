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
    dump_past_statements,
    fetch_creditcard_unsettled_rows,
    fetch_creditcard_overview,
    fetch_creditcard_rows,
    fetch_creditcard_summary,
)
from .fetch_savings import fetch_savings_balance, fetch_savings_last4, fetch_savings_rows
from . import status
from .login import ensure_logged_in
from .parse_rows import normalize_row

CUTOFF_DAYS = 90


def run() -> None:
    cutoff_date = (date.today() - timedelta(days=CUTOFF_DAYS)).isoformat()

    existing_rows = export.load_existing()
    existing_savings = [r for r in existing_rows if r.get("accountType") == "checking"]
    # Unsettled rows are a current-cycle snapshot, replaced every run — kept
    # out of the settled history so a spend that settles isn't counted twice.
    existing_cc = [
        r for r in existing_rows
        if r.get("accountType") == "credit" and r.get("status") != "unsettled"
    ]
    existing_savings_ids = {r["rawStatementRowId"] for r in existing_savings}
    existing_cc_ids = {r["rawStatementRowId"] for r in existing_cc}

    with sync_playwright() as playwright:
        context, page = ensure_logged_in(playwright)

        # No page.goto() past this point on an authenticated page — HDFC
        # force-logs-out on any full navigation/reload (confirmed from a
        # real captured error page: "You are logged out because
        # refresh/back button is disabled on NetBanking!"). Real in-app
        # clicks (src/navigate.py) are fine and expected; page.goto() is not.

        status.write("reading-savings", "Reading savings account…")
        print("\nNavigating to savings/current account statement...")
        navigate.goto_savings(page)

        print(f"Reading savings/current statement (back to {cutoff_date} or already-seen)...")
        savings_last4 = fetch_savings_last4(page)
        # Read before fetch_savings_rows, which may page forward through
        # pagination — the balance only means "current balance" off
        # whatever page is showing first (newest transaction).
        savings_balance = fetch_savings_balance(page)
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

        status.write("reading-cards", "Reading credit cards…")
        print("\nNavigating to credit card list...")
        navigate.goto_creditcard_list(page)
        tiles = navigate.list_creditcard_tiles(page)
        if not tiles:
            raise RuntimeError("No credit card tiles found on the card list page.")
        print(f"Found {len(tiles)} credit card(s): " + ", ".join(
            f"{t['name'] or 'unnamed'} (last4 {t['last4'] or '?'})" for t in tiles
        ))

        cc_new_rows: list[dict] = []
        cc_unsettled_rows: list[dict] = []
        overviews: dict[str, dict] = {}  # last4 -> billing-cycle info
        for i, tile in enumerate(tiles):
            label = status.card_label(tile, i)

            def progress(step: str, _label: str = label) -> None:
                status.write("reading-cards", f"Reading {_label} — {step}", card=_label, step=step)

            progress(f"opening ({i + 1} of {len(tiles)})")
            print(
                f"\nReading credit card statement for {label} "
                f"(back to {cutoff_date} or already-seen)..."
            )
            navigate.open_creditcard_tile(page, i)

            progress("overview")
            navigate.open_overview_tab(page)
            overview = fetch_creditcard_overview(page, debug_suffix=tile["last4"] or str(i))

            progress("billing summary")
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

            progress("unsettled transactions")
            if navigate.open_unsettled_tab(page):
                for raw in fetch_creditcard_unsettled_rows(page):
                    row = normalize_row(**raw, account_type="credit", last4=tile["last4"])
                    row["status"] = "unsettled"
                    cc_unsettled_rows.append(row)
                navigate.open_unbilled_tab(page)  # back to Settled for the rows below

            progress("settled transactions")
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

            # Exploratory only (see dump_past_statements docstring) — no
            # bill-generation-date/due-date field exists anywhere on the
            # Overview tab just scraped above; capture this tab's real
            # markup so those fields can be added for real next.
            progress("past statements")
            if navigate.open_past_statements_tab(page):
                dump_past_statements(page, debug_suffix=tile["last4"] or str(i))

            if i < len(tiles) - 1:
                navigate.goto_creditcard_list(page)  # back to the list for the next card

        status.write("logging-out", "Logging out of HDFC…")
        print("\nLogging out...")
        navigate.logout(page)

        context.close()

    if config.SESSION_STATE_PATH.exists():
        config.SESSION_STATE_PATH.unlink()

    savings_rows = export.merge_rows(existing_savings, savings_new_rows)
    cc_rows = export.merge_rows(existing_cc, cc_new_rows)

    export.write_csv(savings_rows, "hdfc_savings.csv")
    export.write_csv(cc_rows, "hdfc_creditcard.csv")
    export.write_combined_json(savings_rows + cc_rows + cc_unsettled_rows)
    # Billing-cycle snapshot: current state, not fetch history — always
    # overwritten with this run's values, never merged with old ones.
    export.write_json(list(overviews.values()), "hdfc_creditcard_overview.json")

    # Account-balance snapshot — same "current state, always overwritten"
    # shape as the credit card overview above. A list (not one object),
    # even though HDFC_SAVINGS_ACCOUNT_ID only ever selects one account
    # today, so another checking/savings account — this bank or another —
    # can be appended here later without a schema change downstream.
    balances = []
    if savings_balance is not None:
        balances.append({
            "bank": "HDFC",
            "accountType": "checking",
            "last4": savings_last4,
            "balance": savings_balance,
            "currency": "INR",
        })
    export.write_json(balances, "hdfc_account_balances.json")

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
    try:
        run()
    except Exception as exc:
        status.write("error", f"Fetch failed: {exc}")
        raise
    status.write("done", "Fetch finished. Balances and transactions are up to date.")
