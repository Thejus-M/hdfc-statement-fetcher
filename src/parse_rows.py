"""Deterministic (no AI/LLM) parsing of raw scraped statement rows into the
row shape used by omarchy-transactions' Model.js:

  id, date, merchant, amount, currency, bank, accountType, last4,
  source, rawStatementRowId, tracked

Every function here is pure string/regex/date logic — nothing calls out to
any model or external service.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

# HDFC statement dates seen in the wild come in a few formats; try each.
_DATE_FORMATS = ["%d %b %Y", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%Y-%m-%d"]

# HDFC's real UI spells September as "Sept" (4 letters), not the standard
# 3-letter "%b" abbreviation Python expects — confirmed from a live page
# ("12 Sept 2026"). Normalize before matching rather than adding a whole
# extra format just for one month.
_MONTH_FIXUPS = {"Sept": "Sep"}


def parse_date(text: str) -> str:
    """'01 Sep 2026' / '01 Sept 2026' / '01/09/2026' / '01-09-2026' -> '2026-09-01'."""
    cleaned = text.strip()
    for wrong, right in _MONTH_FIXUPS.items():
        cleaned = re.sub(rf"\b{wrong}\b", right, cleaned, flags=re.IGNORECASE)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {text!r}")


_AMOUNT_RE = re.compile(r"[-+]?[\d,]+\.?\d*")


def parse_amount(amount_text: str, dr_cr_text: str = "") -> float:
    """'₹1,234.56' + 'Dr' -> -1234.56 ; '1,234.56' + 'Cr' -> 1234.56.

    Falls back to a leading +/- sign on amount_text itself, or the
    'Dr'/'Cr'/'-' suffix embedded directly in amount_text, when dr_cr_text
    isn't given separately.
    """
    combined = f"{amount_text} {dr_cr_text}".strip()
    match = _AMOUNT_RE.search(amount_text.replace(",", ""))
    if not match:
        raise ValueError(f"No numeric amount found in {amount_text!r}")
    value = abs(float(match.group().replace(",", "")))

    is_debit = bool(re.search(r"\bdr\b|\bdebit\b|^-", combined, re.IGNORECASE))
    is_credit = bool(re.search(r"\bcr\b|\bcredit\b|^\+", combined, re.IGNORECASE))

    if is_debit and not is_credit:
        return -value
    if is_credit and not is_debit:
        return value
    # No explicit marker: honor an embedded sign, default to debit (spend)
    # since that's the overwhelming majority of statement rows.
    if match.group().strip().startswith("-"):
        return -value
    if match.group().strip().startswith("+"):
        return value
    return -value


def make_row_id(*parts: str) -> str:
    """Stable id for a raw row, so re-fetching the same statement window
    doesn't produce duplicate transactions downstream."""
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:16]


def normalize_row(
    *,
    date_text: str,
    description_text: str,
    amount_text: str,
    dr_cr_text: str = "",
    account_type: str,
    last4: str,
    bank: str = "HDFC",
    currency: str = "INR",
) -> dict:
    """Raw scraped strings -> the Model.js row shape."""
    date_iso = parse_date(date_text)
    amount = parse_amount(amount_text, dr_cr_text)
    merchant = " ".join(description_text.split())  # collapse odd whitespace
    row_id = make_row_id(date_text, description_text, amount_text, dr_cr_text, last4)

    return {
        "id": f"hdfc-{row_id}",
        "date": date_iso,
        "merchant": merchant,
        "amount": amount,
        "currency": currency,
        "bank": bank,
        "accountType": account_type,
        "last4": last4,
        "source": "bank-scrape",
        "rawStatementRowId": row_id,
        "tracked": False,
    }
