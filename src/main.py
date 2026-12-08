"""Entry point: python -m src.main

Logs in (QR scan), fetches both statements —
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

import os
import sys
from contextlib import suppress
from datetime import date, timedelta

from playwright.sync_api import sync_playwright

from . import config, export, navigate, popups, store
from .fetch_creditcard import (
    dump_past_statements,
    fetch_creditcard_unsettled_rows,
    fetch_creditcard_overview,
    fetch_creditcard_rows,
    fetch_creditcard_summary,
)
from .fetch_savings import fetch_savings_balance, fetch_savings_last4, fetch_savings_rows
from . import status
from .guard import ActionNeeded, FetchError, run_main
from .login import ensure_logged_in
from .parse_rows import make_row_id, normalize_row

CUTOFF_DAYS = 90
# HDFC_FULL_HISTORY=1 (the hdfc-fetch-all command): read every row HDFC still
# shows, back to the oldest. No date cutoff, no stopping at a saved row, and
# the page/scroll caps are lifted. Rows already saved are not duplicated: the
# save step keys each row by its id.
FULL_HISTORY = os.environ.get("HDFC_FULL_HISTORY") == "1" or "--all" in sys.argv[1:]


def _saved_ids(account_type: str, last4: str) -> set[str]:
    return set() if FULL_HISTORY else _saved_raw_ids(account_type, last4)


def _stop_before(account_type: str, last4: str) -> str | None:
    return None if FULL_HISTORY else _overlap_start(account_type, last4)


def run() -> str:
    cutoff_date = None if FULL_HISTORY else (date.today() - timedelta(days=CUTOFF_DAYS)).isoformat()
    if FULL_HISTORY:
        from . import fetch_creditcard as _cc, fetch_savings as _sv
        _sv.MAX_PAGES = _cc.MAX_SCROLLS = 2000
        print("FULL HISTORY: reading every row HDFC still shows.", flush=True)

    # Settled rows already saved (unsettled ones are a snapshot, replaced
    # every run, so they never stop the walk back through history).
    warnings: list[str] = []
    savings_balance = None
    card_reads: dict[str, tuple[list, list, dict | None]] = {}  # last4 -> settled, unsettled, overview

    with sync_playwright() as playwright:
        browser, context, page = ensure_logged_in(playwright)
        logged_in = True
        try:
            # No page.goto() past this point on an authenticated page — HDFC
            # force-logs-out on any full navigation/reload (confirmed from a
            # real captured error page: "You are logged out because
            # refresh/back button is disabled on NetBanking!"). Real in-app
            # clicks (src/navigate.py) are fine and expected; page.goto() is not.

            status.write("reading-savings", "Reading savings account…")
            popups.ensure_logged_in_still(page, "login")
            print("\nNavigating to savings/current account statement...")
            navigate.goto_savings(page)
            popups.ensure_logged_in_still(page, "opening savings")

            print(f"Reading savings/current statement (back to {cutoff_date or "the oldest row"} or already-seen)...")
            savings_last4 = fetch_savings_last4(page)
            if not savings_last4:
                raise FetchError("Couldn't read the HDFC savings account number.")
            # Read before fetch_savings_rows, which may page forward through
            # pagination — the balance only means "current balance" off
            # whatever page is showing first (newest transaction).
            savings_balance = fetch_savings_balance(page)
            if savings_balance is None:
                # kept for the next look at why the balance was not on the page
                with suppress(Exception):
                    config.ensure_output_dir()
                    (config.OUTPUT_DIR / "debug_savings_balance.html").write_text(page.content(), encoding="utf-8")
            savings_raw = fetch_savings_rows(
                page,
                last4=savings_last4,
                existing_ids=_saved_ids("checking", savings_last4),
                cutoff_date=cutoff_date,
                known_stop_before=_stop_before("checking", savings_last4),
            )
            savings_new_rows = _rows(savings_raw, "checking", savings_last4)
            print(f"  -> {len(savings_new_rows)} new rows")
            if FULL_HISTORY:
                from . import probe
                probe.probe(page, "Savings statement", savings_raw)

            status.write("reading-cards", "Reading credit cards…")
            popups.ensure_logged_in_still(page, "savings")
            print("\nNavigating to credit card list...")
            navigate.goto_creditcard_list(page)
            tiles = navigate.list_creditcard_tiles(page)
            if not tiles:
                raise FetchError("No credit cards were found on HDFC's card list page.")
            if any(not t["last4"] for t in tiles):
                from .guard import dump
                where = dump(page, config.OUTPUT_DIR, "card-number")
                raise FetchError("Couldn't read a credit card's number on HDFC's card list page "
                                 f"(page saved to output/{where}).")
            print(f"Found {len(tiles)} credit card(s): " + ", ".join(
                f"{t['name'] or 'unnamed'} (last4 {t['last4']})" for t in tiles
            ))

            cc_new_rows: list[dict] = []
            for i, tile in enumerate(tiles):
                label = status.card_label(tile, i)

                def progress(step: str, _label: str = label) -> None:
                    status.write("reading-cards", f"Reading {_label} — {step}", card=_label, step=step)

                # One card failing (changed tab, card error) keeps the
                # others: its previous rows and overview are kept as they
                # were, and the run ends "done" with a warning.
                try:
                    progress(f"opening ({i + 1} of {len(tiles)})")
                    print(f"\nReading credit card statement for {label} (back to {cutoff_date or "the oldest row"} or already-seen)...")
                    popups.ensure_logged_in_still(page, f"{label}")
                    navigate.open_creditcard_tile(page, i)

                    progress("overview")
                    navigate.open_overview_tab(page)
                    overview = fetch_creditcard_overview(page, debug_suffix=tile["last4"])

                    progress("billing summary")
                    navigate.open_unbilled_tab(page)
                    navigate.open_settled_tab(page)
                    summary = fetch_creditcard_summary(page)
                    # "Unbilled Amount" (Overview tab) and "Total Spent" (this
                    # page) are the same figure, but Unbilled Amount always
                    # renders (even as ₹0.00) while Total Spent's summary card
                    # only appears when there's at least one settled transaction
                    # this cycle. Prefer the more reliable one.
                    overview["spent_this_cycle"] = overview["unbilled_amount"] or summary["spent_this_cycle"]
                    overview["credited_this_cycle"] = summary["credited_this_cycle"]
                    overview["name"] = tile["name"]
                    overview["last4"] = tile["last4"]

                    progress("settled transactions")
                    cc_raw = fetch_creditcard_rows(
                        page,
                        last4=tile["last4"],
                        existing_ids=_saved_ids("credit", tile["last4"]),
                        cutoff_date=cutoff_date,
                        known_stop_before=_stop_before("credit", tile["last4"]),
                    )
                    # the card's table as the page drew it: a layout change (the debit/credit mark went on
                    # 2026-11-30) is there to see at once
                    with suppress(Exception):
                        config.ensure_output_dir()
                        (config.OUTPUT_DIR / f"debug_card_rows_{tile['last4']}.html").write_text(page.content(), encoding="utf-8")
                    card_rows = _rows(cc_raw, "credit", tile["last4"], card_name=tile["name"])
                    if FULL_HISTORY:
                        from . import probe
                        probe.probe(page, f"Card {tile['last4']} statement", cc_raw)

                    progress("unsettled transactions")
                    card_unsettled = None  # None = this card has no Unsettled tab: leave saved ones
                    if navigate.open_unsettled_tab(page):
                        card_unsettled = _rows(fetch_creditcard_unsettled_rows(page), "credit", tile["last4"],
                                               card_name=tile["name"], status="unsettled")

                    # Only kept once the whole card was read. An overview
                    # with nothing in it keeps the saved one.
                    has_overview = overview.get("unbilled_amount") or overview.get("total_outstanding")
                    card_reads[tile["last4"]] = (card_rows, card_unsettled, overview if has_overview else None)
                    cc_new_rows.extend(card_rows)
                    print(f"  -> {len(cc_raw)} new rows")

                    if os.environ.get("HDFC_DEBUG_DUMPS") == "1":
                        progress("past statements")
                        if navigate.open_past_statements_tab(page):
                            dump_past_statements(page, debug_suffix=tile["last4"])
                except ActionNeeded:
                    raise
                except FetchError as exc:
                    warnings.append(f"{label}: {exc.message}")
                    print(f"WARNING: {label}: {exc.message}", flush=True)

                if i < len(tiles) - 1:
                    navigate.goto_creditcard_list(page)  # back to the list for the next card

            # Dumps of pages not read yet (past statements, deposits, the statement date picker), for a
            # later reader. Never changes the data above and never stops the run.
            try:
                status.write("snapshot", "Saving page snapshots…")
                from . import snapshot
                snapshot.take(page)
            except Exception as exc:
                print(f"snapshot skipped: {exc}", flush=True)

            status.write("logging-out", "Logging out of HDFC…")
            print("\nLogging out...")
            navigate.logout(page)
            logged_in = False
        finally:
            if logged_in:
                with suppress(Exception):
                    navigate.logout(page)
            with suppress(Exception):
                context.close()
            with suppress(Exception):
                browser.close()

    # Everything is saved only after the browser work is over, in one
    # database transaction per account.
    conn = store.conn()
    savings_id = store.ingest.ensure_account(conn, "HDFC", "checking", savings_last4)
    added = store.ingest.upsert_rows(conn, savings_id, savings_new_rows)
    if MARKS_MISSING:
        warnings.append("; ".join(MARKS_MISSING) + " (sign guessed; the page is in output/debug_card_rows_*.html)")
    if savings_balance is None:
        # Not read off the page: work it out from the saved rows (the newest balance the bank printed,
        # plus every newer row). Only when even that fails is the previous balance kept.
        savings_balance = store.ingest.balance_from_saved_rows(conn, savings_id)
        warnings.append("savings balance not read off the page; worked out from the rows"
                        if savings_balance is not None else "savings balance not read; kept the previous one")
    store.ingest.set_balance(conn, savings_id, savings_balance)
    for last4, (settled, unsettled, overview) in card_reads.items():
        card_id = store.ingest.ensure_account(conn, "HDFC", "credit", last4)
        added += store.ingest.upsert_rows(conn, card_id, settled)
        # one row per transaction the website shows: a copy saved under another id goes, links kept
        store.ingest.merge_same_rows(conn, card_id)
        if unsettled is not None:
            store.ingest.replace_unsettled(conn, card_id, unsettled)
        if overview is not None:
            store.ingest.set_card_cycle(conn, card_id, overview)
        # the saved rows must add up to what the website shows: a gap is a copy or a missing row
        gap = store.ingest.card_rows_gap(conn, card_id)
        if gap is not None and abs(gap) >= 1:
            warnings.append(f"card ••{last4}: the saved purchases differ from HDFC's unbilled amount by ₹{gap:,.2f}")

    history = ""
    if FULL_HISTORY:
        # the read went back to the oldest row HDFC shows: mark each account as holding its full history
        firsts = []
        for aid, name in [(savings_id, f"savings ••{savings_last4}")] + [
                (store.ingest.account_id("HDFC", "credit", l4), f"card ••{l4}") for l4 in card_reads]:
            first = store.ingest.mark_full_history(conn, aid)
            if first:
                firsts.append(f"{name} from {date.fromisoformat(first):%d %b %Y}")
        history = " Full history: " + ", ".join(firsts) + "." if firsts else ""

    if sys.stdout.isatty():  # the widget log gets counts only
        export.print_table(savings_new_rows, "HDFC Savings/Current (new)")
        for tile in tiles:
            settled = card_reads.get(tile["last4"], ([], None, None))[0]
            export.print_table(settled, f"HDFC Credit Card — {tile['name'] or tile['last4']} (new)")

    message = (f"HDFC: {added} new transactions ({len(savings_new_rows)} savings, {len(cc_new_rows)} card), "
               f"{store.ingest.count(conn, 'HDFC')} saved.{history}")
    if warnings:
        message += " Warnings: " + "; ".join(warnings)
    return message, added, store.ingest.count(conn, 'HDFC')


# Saved rows newer than (newest saved date - this) are skipped, not a
# reason to stop: late-settling rows can be listed below them.
OVERLAP_DAYS = 7


def _saved_raw_ids(account_type: str, last4: str) -> set[str]:
    """This account's settled rows already saved (unsettled ones are a
    snapshot replaced every run, so they never stop the walk)."""
    return {r[0] for r in store.conn().execute(
        "SELECT raw_row_id FROM transactions WHERE account_id = ? AND status = 'settled'",
        (store.ingest.account_id("HDFC", account_type, last4),))}


def _overlap_start(account_type: str, last4: str) -> str | None:
    newest = store.conn().execute(
        "SELECT MAX(date) FROM transactions WHERE account_id = ? AND status = 'settled'",
        (store.ingest.account_id("HDFC", account_type, last4),)).fetchone()[0]
    return (date.fromisoformat(newest) - timedelta(days=OVERLAP_DAYS)).isoformat() if newest else None


def _known_marks(last4: str) -> dict[tuple, str]:
    """The debit/credit mark each card row was saved with, by (date text, description, amount text)."""
    try:
        return {(r[0], r[1], r[2]): r[3] for r in store.conn().execute(
            "SELECT date_text, description, amount_text, dr_cr_text FROM hdfc_card_transactions "
            "WHERE account_id = ? AND dr_cr_text != ''", (store.ingest.account_id("HDFC", "credit", last4),))}
    except Exception:
        return {}


MARKS_MISSING: list[str] = []   # cards whose rows came without a debit/credit mark (the run's warning)


def _rows(raws: list[dict], account_type: str, last4: str, card_name: str = "", status: str = "settled") -> list[dict]:
    """Scraped rows (newest first) -> database rows with HDFC's own fields.
    Two identical rows in one statement (same day, text and amount) are
    both kept: the n-th repeat gets "-n" on its id. The first keeps the
    plain id, so ids saved before this stay the same."""
    seen: dict[str, int] = {}
    out = []
    known = _known_marks(last4) if account_type == "credit" else {}
    saved = _saved_raw_ids("credit", last4) if account_type == "credit" else set()
    unmarked = 0
    for k, r in enumerate(raws):
        if account_type == "credit" and not (r.get("dr_cr_text") or "").strip():
            # the page showed no debit/credit mark: the same row saved before knows its sign
            mark = known.get((r.get("date_text"), r.get("description_text"), r.get("amount_text")))
            if mark:
                r = {**r, "dr_cr_text": mark}
            else:
                unmarked += 1
        row = normalize_row(**{f: r[f] for f in ("date_text", "description_text", "amount_text", "dr_cr_text",
                                                 "closing_balance_text") if f in r},
                            account_type=account_type, last4=last4)
        # saved while the page showed no mark: keep that id, or the row counts as "new" on every run
        plain = make_row_id(r.get("date_text"), r.get("description_text"), r.get("amount_text"), "", last4)
        if account_type == "credit" and plain in saved and row["rawStatementRowId"] not in saved:
            row["id"], row["rawStatementRowId"] = f"hdfc-{plain}", plain
        n = seen.get(row["id"], 0)
        seen[row["id"]] = n + 1
        if n:
            row["id"] += f"-{n}"
            row["rawStatementRowId"] += f"-{n}"
        raw = {"date_text": r.get("date_text"), "description": r.get("description_text"),
               "amount_text": r.get("amount_text"), "dr_cr_text": r.get("dr_cr_text")}
        if account_type == "credit":
            raw.update(status=status, card_name=card_name)
        else:
            raw.update(ref_no=r.get("ref_no"), closing_balance_text=r.get("closing_balance_text"))
        out.append({**row, "status": status, "seq": len(raws) - k, "raw": raw})
    if unmarked:
        MARKS_MISSING.append(f"{unmarked} {status} row(s) on card ••{last4} without a debit/credit mark")
    return out


if __name__ == "__main__":
    run_main(run, status.write, "HDFC", config.OUTPUT_DIR)
