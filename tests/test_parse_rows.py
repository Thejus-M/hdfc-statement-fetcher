import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.parse_rows import make_row_id, normalize_row, parse_amount, parse_date


def test_parse_date_formats():
    assert parse_date("01 Sep 2026") == "2026-09-01"
    assert parse_date("01/09/2026") == "2026-09-01"
    assert parse_date("01-09-2026") == "2026-09-01"
    assert parse_date("2026-09-01") == "2026-09-01"


def test_parse_date_hdfc_sept_quirk():
    # HDFC's real UI spells September "Sept" (4 letters), confirmed live.
    assert parse_date("12 Sept 2026") == "2026-09-12"


def test_parse_amount_debit_credit_markers():
    assert parse_amount("1,234.56", "Dr") == -1234.56
    assert parse_amount("1,234.56", "Cr") == 1234.56
    assert parse_amount("₹42.17 Dr") == -42.17
    assert parse_amount("₹2,450.00 Cr") == 2450.00


def test_parse_amount_embedded_sign_fallback():
    assert parse_amount("-89.23") == -89.23
    assert parse_amount("+2450.00") == 2450.00
    # no marker at all -> defaults to a debit (spend), the common case
    assert parse_amount("55.40") == -55.40


def test_make_row_id_is_stable_and_distinct():
    a = make_row_id("2026-09-10", "Trader Joe's", "42.17", "Dr")
    b = make_row_id("2026-09-10", "Trader Joe's", "42.17", "Dr")
    c = make_row_id("2026-09-10", "Trader Joe's", "42.18", "Dr")
    assert a == b
    assert a != c


def test_normalize_row_savings_debit():
    row = normalize_row(
        date_text="10 Sep 2026",
        description_text="  AMAZON   PAY   INDIA  ",
        amount_text="1,234.56",
        dr_cr_text="Dr",
        account_type="checking",
        last4="1234",
    )
    assert row["date"] == "2026-09-10"
    assert row["merchant"] == "AMAZON PAY INDIA"
    assert row["amount"] == -1234.56
    assert row["currency"] == "INR"
    assert row["bank"] == "HDFC"
    assert row["accountType"] == "checking"
    assert row["last4"] == "1234"
    assert row["source"] == "bank-scrape"
    assert row["tracked"] is False
    assert row["id"] == f"hdfc-{row['rawStatementRowId']}"


def test_normalize_row_credit_card_credit():
    row = normalize_row(
        date_text="01/09/2026",
        description_text="REFUND - FLIPKART",
        amount_text="500.00",
        dr_cr_text="Cr",
        account_type="credit",
        last4="9821",
    )
    assert row["amount"] == 500.00
    assert row["accountType"] == "credit"
