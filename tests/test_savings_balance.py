"""balance_from_rows: the savings balance when the newest row has no closing balance yet."""
from src.fetch_savings import balance_from_rows


def row(amount, direction, closing=""):
    return {"amount_text": amount, "dr_cr_text": direction, "closing_balance_text": closing}


def test_newest_row_closing_balance():
    assert balance_from_rows([row("₹129.00", "Debit", "₹18,250.45")]) == 18250.45


def test_zero_closing_balance_is_a_balance():
    assert balance_from_rows([row("₹6,145.25", "Debit", "₹0.00")]) == 0.0


def test_new_row_without_balance_worked_back():
    # 2026-11-30: the transfer that emptied the account showed no closing balance yet
    rows = [row("₹6,145.25", "Debit"), row("₹205.15", "Credit", "₹6,145.25")]
    assert balance_from_rows(rows) == 0.0
    rows = [row("₹50.00", "Credit"), row("₹10.00", "Debit"), row("₹1.00", "Credit", "₹100.00")]
    assert balance_from_rows(rows) == 140.0


def test_unreadable_newer_row_gives_none():
    assert balance_from_rows([row("₹10.00", ""), row("₹1.00", "Credit", "₹100.00")]) is None
    assert balance_from_rows([row("", "Debit"), row("₹1.00", "Credit", "₹100.00")]) is None
    assert balance_from_rows([]) is None
