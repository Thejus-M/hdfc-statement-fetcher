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


def test_parse_amount_channel_prefix_fallback_when_dr_cr_text_empty():
    # dr_cr_text came back empty (e.g. the hidden Debit/Credit span hadn't
    # data-bound yet) -> fall back to the channel-routed description's own
    # embedded CR/DR marker instead of defaulting to debit.
    assert parse_amount("45,000.00", "", "NEFT CR-ICICI-SALARY SEP26") == 45000.00
    assert parse_amount("1,200.00", "", "IMPS DR-SOME BANK-PAYMENT") == -1200.00
    # an explicit dr_cr_text still wins over the description, even if they'd
    # disagree (dr_cr_text is the dedicated, normally-reliable signal).
    assert parse_amount("500.00", "Dr", "NEFT CR-SOMETHING") == -500.00


def test_parse_amount_channel_prefix_does_not_misfire_on_merchant_name():
    # "DR" appearing inside an ordinary merchant name (not a channel
    # prefix at the start of the description) must not be mistaken for a
    # Dr/Cr marker -> still falls through to the debit default.
    assert parse_amount("300.00", "", "DR REDDY LABS PHARMACY") == -300.00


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


def test_a_payment_to_the_card_is_money_in_whatever_its_icon_says():
    from src.parse_rows import normalize_row
    r = normalize_row(date_text="30 Nov 2026", description_text="Credit Card Payment", amount_text="₹8,250.00",
                      dr_cr_text="debit icon", account_type="credit", last4="2202")
    assert r["amount"] == 8250.0
    # a purchase keeps its debit sign; a savings row is not touched
    r = normalize_row(date_text="30 Nov 2026", description_text="Demo Fuels", amount_text="₹412.35",
                      dr_cr_text="debit icon", account_type="credit", last4="3303")
    assert r["amount"] == -412.35
    r = normalize_row(date_text="30 Nov 2026", description_text="Credit Card Payment", amount_text="₹8,250.00",
                      dr_cr_text="Debit", account_type="checking", last4="1101")
    assert r["amount"] == -8250.0


def test_a_card_row_without_its_mark_keeps_its_old_id():
    # 2026-11-30: HDFC stopped drawing the debit icon; the row must keep the id it was saved with
    from src.parse_rows import normalize_row
    kw = dict(date_text="24 Nov 2026", description_text="Upi-demo Grill House", amount_text="₹290.00",
              account_type="credit", last4="2202")
    old = normalize_row(dr_cr_text="debit icon", **kw)
    new = normalize_row(dr_cr_text="", **kw)
    assert new["id"] == old["id"] and new["amount"] == old["amount"] == -290.0
    # a credit read with its mark keeps its own id; savings rows are not touched
    assert normalize_row(dr_cr_text="credit icon", **kw)["id"] != old["id"]
    s = dict(kw, account_type="checking", last4="1101")
    assert normalize_row(dr_cr_text="", **s)["id"] != normalize_row(dr_cr_text="Debit", **s)["id"]
