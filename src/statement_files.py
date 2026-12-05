"""Reads HDFC statement files (downloaded by src/history.py) into the raw row
shape `main._rows` takes: date_text, description_text, amount_text,
dr_cr_text, closing_balance_text.

Two layouts, found by their header row, not by position:
  - savings "Delimited": Date, Narration, Value Dat, Debit Amount,
    Credit Amount, Chq/Ref Number, Closing Balance (comma separated).
  - card CSV / "~|~" text: a date column, a description column, an amount
    column and, when present, a Debit/Credit column (else "Cr" on the amount).
Lines before the header (account details) and after the rows (totals) are
skipped. A file with no recognised header raises ValueError, so it is never
read as empty by mistake."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

_DATE_IN = ("%d/%m/%y", "%d/%m/%Y", "%d-%m-%Y", "%d-%m-%y", "%d %b %Y", "%d %b %y", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S",
            "%d-%b-%Y", "%d-%b-%y")


def _date(text: str) -> str | None:
    """Any HDFC date spelling -> 'DD/MM/YYYY' (a form parse_rows.parse_date reads), or None."""
    t = " ".join((text or "").split())
    for fmt in _DATE_IN:
        try:
            return datetime.strptime(t, fmt).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return None


def _split(line: str) -> list[str]:
    if "~|~" in line:
        return [c.strip() for c in line.split("~|~")]
    return [c.strip() for c in next(csv.reader([line]))]


def _find(header: list[str], *words: str) -> int | None:
    for i, h in enumerate(header):
        low = h.lower()
        if any(w in low for w in words):
            return i
    return None


def _number(text: str) -> float:
    t = re.sub(r"[^\d.\-]", "", text or "")
    try:
        return float(t) if t not in ("", "-", ".") else 0.0
    except ValueError:
        return 0.0


def parse(text: str) -> list[dict]:
    """Raw rows, in file order. Raises ValueError when no header is found."""
    lines = [l for l in text.replace("\r", "").split("\n")]
    for n, line in enumerate(lines):
        if not line.strip():
            continue
        cols = _split(line)
        d = _find(cols, "date")
        desc = _find(cols, "narration", "description", "particular", "details")
        if d is None or desc is None:
            continue
        debit = _find(cols, "debit amount", "withdrawal")
        credit = _find(cols, "credit amount", "deposit")
        bal = _find(cols, "closing balance", "balance")
        amt = _find([c if not re.search(r"debit amount|credit amount", c, re.I) else "" for c in cols], "amt", "amount")
        # the sign column ("Debit / Credit", "Dr/Cr"); "Transaction type" (Domestic/International) is not one
        drcr = _find(cols, "debit / credit", "debit/credit", "dr/cr", "cr/dr", "dr / cr")
        if (debit is None or credit is None) and amt is None:
            continue
        return list(_rows(lines[n + 1:], d, desc, debit, credit, amt, drcr, bal))
    raise ValueError("no statement header found")


def _rows(lines, d, desc, debit, credit, amt, drcr, bal):
    for line in lines:
        if not line.strip():
            continue
        cols = _split(line)
        if len(cols) <= max(i for i in (d, desc) if i is not None):
            continue
        day = _date(cols[d])
        if not day:
            continue  # a totals or note line
        if debit is not None and credit is not None and amt is None:
            out_v, in_v = _number(cols[debit]) if debit < len(cols) else 0, _number(cols[credit]) if credit < len(cols) else 0
            if not out_v and not in_v:
                continue
            amount_text, mark = (f"{in_v:.2f}", "Cr") if in_v else (f"{out_v:.2f}", "Dr")
        else:
            raw = cols[amt] if amt < len(cols) else ""
            if not re.search(r"\d", raw):
                continue
            mark = cols[drcr] if drcr is not None and drcr < len(cols) else ""
            if not mark:
                mark = "Cr" if re.search(r"\bcr\b", raw, re.I) else "Dr"
            amount_text = f"{abs(_number(raw)):.2f}"
        yield {
            "date_text": day,
            "description_text": " ".join(cols[desc].split()),
            "amount_text": amount_text,
            "dr_cr_text": "Cr" if re.search(r"cr|credit", mark, re.I) else "Dr",
            "closing_balance_text": cols[bal] if bal is not None and bal < len(cols) else "",
        }


def read_file(path) -> list[dict]:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return parse(raw.decode(enc))
        except UnicodeDecodeError:
            continue
    return parse(raw.decode("latin-1", "replace"))
