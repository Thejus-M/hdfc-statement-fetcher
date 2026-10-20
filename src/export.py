"""Writes normalized rows to CSV + a combined JSON file, in the exact shape
omarchy-transactions' Model.js uses.
"""
from __future__ import annotations

import csv
import io
import json

from . import config
from .guard import atomic_write_text, backup, read_json_list

FIELDNAMES = [
    "id",
    "date",
    "merchant",
    "amount",
    "currency",
    "bank",
    "accountType",
    "last4",
    "source",
    "rawStatementRowId",
    "tracked",
]


def write_csv(rows: list[dict], filename: str) -> None:
    config.ensure_output_dir()
    path = config.OUTPUT_DIR / filename
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDNAMES, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    atomic_write_text(path, buffer.getvalue())
    print(f"Wrote {len(rows)} rows to {path}")


def write_combined_json(rows: list[dict], filename: str = "hdfc_transactions.json") -> None:
    config.ensure_output_dir()
    path = config.OUTPUT_DIR / filename
    backup(path)
    atomic_write_text(path, json.dumps(rows, indent=2))
    print(f"Wrote {len(rows)} rows to {path}")


def write_json(data, filename: str) -> None:
    """Writes any JSON-serializable data (not necessarily a row list —
    e.g. the credit-card billing-cycle snapshot) to output/`filename`."""
    config.ensure_output_dir()
    path = config.OUTPUT_DIR / filename
    atomic_write_text(path, json.dumps(data, indent=2))
    print(f"Wrote {path}")


def load_existing(filename: str = "hdfc_transactions.json") -> list[dict]:
    """Reads a previous run's combined JSON output; [] on a first run. A
    corrupt file is moved aside and stops the run: treating it as empty
    would overwrite the saved history with only this run's rows."""
    return read_json_list(config.OUTPUT_DIR / filename)


def load_json(filename: str, default):
    """A previous snapshot file (balances, card overview), or `default`."""
    path = config.OUTPUT_DIR / filename
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def merge_rows(existing: list[dict], new: list[dict]) -> list[dict]:
    """Combines a previous run's rows with newly fetched ones, deduped by
    `rawStatementRowId` (new wins on a collision, though the id is a
    content hash so a real collision means identical content anyway),
    sorted newest-first."""
    by_id: dict[str, dict] = {r["rawStatementRowId"]: r for r in existing}
    for r in new:
        by_id[r["rawStatementRowId"]] = r
    return sorted(by_id.values(), key=lambda r: r["date"], reverse=True)


_TABLE_WIDTHS = {"date": 10, "merchant": 42, "amount": 15, "last4": 6}


def _group_indian(value: float) -> str:
    """1234567.8 -> '12,34,567.80' (lakh/crore grouping)."""
    int_part, dec_part = f"{abs(value):.2f}".split(".")
    head, tail = int_part[:-3], int_part[-3:]
    if head:
        head = ",".join(
            [head[::-1][i:i + 2][::-1] for i in range(0, len(head), 2)][::-1]
        )
        tail = head + "," + tail
    return f"{tail}.{dec_part}"


def _format_amount(amount: float) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}₹{_group_indian(amount)}"  # ₹


def print_table(rows: list[dict], title: str) -> None:
    """Prints rows as a simple aligned table to the terminal."""
    w = _TABLE_WIDTHS
    print(f"\n{title} ({len(rows)} rows)")
    if not rows:
        print("  (no rows)")
        return

    header = (
        f"  {'Date':<{w['date']}}  {'Merchant':<{w['merchant']}}  "
        f"{'Amount':>{w['amount']}}  {'Last4':<{w['last4']}}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))
    for r in rows:
        merchant = r["merchant"]
        if len(merchant) > w["merchant"]:
            merchant = merchant[: w["merchant"] - 1] + "…"
        amount = _format_amount(r["amount"])
        print(
            f"  {r['date']:<{w['date']}}  {merchant:<{w['merchant']}}  "
            f"{amount:>{w['amount']}}  {r['last4']:<{w['last4']}}"
        )


def print_card_summary(title: str, overview: dict) -> None:
    """Prints a small billing-cycle recap block for one credit card.
    Fields the scraper couldn't find show as 'Unknown' rather than being
    silently omitted, so gaps are obvious at a glance — see
    fetch_creditcard.fetch_creditcard_overview()'s docstring for the
    confirmed real markup these come from."""

    def _f(key: str) -> str:
        return overview.get(key) or "Unknown"

    last_payment = _f("last_payment_amount")
    if overview.get("last_payment_date"):
        last_payment += f" on {overview['last_payment_date']}"

    print(f"\n{title}")
    print(f"  Spent this cycle   : {_f('spent_this_cycle')}")
    print(f"  Upcoming payment   : {_f('upcoming_payment_due')}")
    print(f"  Total outstanding  : {_f('total_outstanding')}")
    print(f"  Bill status        : {_f('payment_status')}")
    print(f"  Last payment       : {last_payment}")
