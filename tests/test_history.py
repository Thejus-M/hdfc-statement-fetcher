from datetime import date

from src.history import month_plan


def test_month_plan_newest_first_no_future():
    plan = month_plan(["2026", "2025"], date(2026, 12, 5))
    assert plan[0] == (2026, 12) and plan[11] == (2026, 1) and plan[12] == (2025, 12) and plan[-1] == (2025, 1)
    assert len(plan) == 24
    assert month_plan(["2026"], date(2026, 3, 1)) == [(2026, 3), (2026, 2), (2026, 1)]
