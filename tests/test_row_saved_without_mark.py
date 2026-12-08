"""A card row saved while the page showed no debit/credit mark keeps its id (it counted as "new" every run)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import main
from src.parse_rows import make_row_id

RAW = {"date_text": "25 Nov 2026", "description_text": "Demo Person K Sampletown I",
       "amount_text": "₹276.00", "dr_cr_text": "debit icon"}


def test_saved_id_is_kept(monkeypatch):
    plain = make_row_id(RAW["date_text"], RAW["description_text"], RAW["amount_text"], "", "3303")
    monkeypatch.setattr(main, "_saved_raw_ids", lambda *_: {plain})
    monkeypatch.setattr(main, "_known_marks", lambda *_: {})
    row = main._rows([RAW], "credit", "3303")[0]
    assert (row["id"], row["rawStatementRowId"]) == (f"hdfc-{plain}", plain)
