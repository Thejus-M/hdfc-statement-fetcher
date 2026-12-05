from src.statement_files import parse

SAVINGS = """
  Account Branch :X
Date     ,Narration                                                                                                                ,Value Dat,Debit Amount       ,Credit Amount      ,Chq/Ref Number   ,Closing Balance
01/04/25  ,UPI-SHOP-X@OK-123-UPI                                                                                                   ,01/04/25 ,          448.10   ,             0.00  ,0000123        ,        9551.90
02/04/25  ,NEFT CR-ICIC-SALARY                                                                                                     ,02/04/25 ,            0.00   ,          5000.00  ,N12           ,       14551.90
"""

CARD = """Transaction type~|~Primary / Addon Customer Name~|~DATE~|~Description~|~REWARDS~|~AMT~|~Debit / Credit~|~
Domestic~|~A B~|~13/09/2025 12:01:00~|~SWIGGY BANGALORE~|~4~|~450.00~|~~|~
Domestic~|~A B~|~15/09/2025 00:00:00~|~CC PAYMENT~|~~|~1000.00~|~Cr~|~
"""


def test_savings_delimited():
    rows = parse(SAVINGS)
    assert [(r["date_text"], r["amount_text"], r["dr_cr_text"]) for r in rows] == [
        ("01/04/2025", "448.10", "Dr"), ("02/04/2025", "5000.00", "Cr")]
    assert rows[0]["closing_balance_text"] == "9551.90"


def test_card_tilde():
    rows = parse(CARD)
    assert [(r["date_text"], r["amount_text"], r["dr_cr_text"]) for r in rows] == [
        ("13/09/2025", "450.00", "Dr"), ("15/09/2025", "1000.00", "Cr")]


def test_no_header_raises():
    import pytest
    with pytest.raises(ValueError):
        parse("nothing here\n1,2,3\n")
