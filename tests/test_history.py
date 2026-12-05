from datetime import date

from src.history import month_plan


def test_month_plan_newest_first_no_future():
    plan = month_plan(["2026", "2025"], date(2026, 12, 5))
    assert plan[0] == (2026, 12) and plan[11] == (2026, 1) and plan[12] == (2025, 12) and plan[-1] == (2025, 1)
    assert len(plan) == 24
    assert month_plan(["2026"], date(2026, 3, 1)) == [(2026, 3), (2026, 2), (2026, 1)]


ROWS_HTML = """<bb-card-statement-table><div class="row"><div class="col-12"><div class="bb-stack cc-statement-table-header">
<div class="col-sm-2 ps-2">Date</div><div class="col-sm-7">Details</div><div class="col-sm-2 text-end">Amount</div></div></div></div>
<div class="row"><div class="col-12"><div class="bb-stack"><div class="col-sm-2 ps-2 align-self-start"> 25 Nov 2025 </div>
<div class="col-sm-7"><span>UPI-SHOP</span></div><div class="col-sm-2 text-end"><span>₹</span><span>621</span><span>.</span><span>40</span></div>
<div class="col-sm-1"><div class="transaction-debit-sign"></div></div></div></div>
<div class="col-12"><div class="bb-stack"><div class="col-sm-2 ps-2"> 16 Nov 2025 </div><div class="col-sm-7"><span>BPPY CC PAYMENT</span></div>
<div class="col-sm-2 text-end"><span>₹140.00</span></div><div class="col-sm-1"><div class="transaction-credit-sign"></div></div></div></div></div>
</bb-card-statement-table>"""


def test_read_rows_div_table():
    from playwright.sync_api import sync_playwright
    from src.history import _read_rows
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(ROWS_HTML)
        rows = _read_rows(pg)
        b.close()
    assert [(r["date_text"], r["amount_text"], r["dr_cr_text"]) for r in rows] == [
        ("25 Nov 2025", "₹621.40", "Dr"), ("16 Nov 2025", "₹140.00", "Cr")]
