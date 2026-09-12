"""Writes normalized rows to CSV + a combined JSON file, in the exact shape
omarchy-transactions' Model.js uses.
"""
from __future__ import annotations

import csv
import json

from . import config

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
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {path}")


def write_combined_json(rows: list[dict], filename: str = "hdfc_transactions.json") -> None:
    config.ensure_output_dir()
    path = config.OUTPUT_DIR / filename
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"Wrote {len(rows)} rows to {path}")
