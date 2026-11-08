"""Full-history diagnostics (HDFC_FULL_HISTORY=1 only): where a list ended and
which date controls the page offers. Written to the run log and to output/debug.
Never raises: a probe must not cost the run."""
from __future__ import annotations

from playwright.sync_api import Page

from . import config
from .guard import dump
from .parse_rows import parse_date


def visible_labels(page: Page, limit: int = 60) -> list[str]:
    labels = page.evaluate("""() => [...document.querySelectorAll(
        'button, [role=tab], [role=option], select, input, mat-select, label, a')]
      .filter(e => e.offsetParent !== null)
      .map(e => (e.innerText || e.getAttribute('placeholder') || e.getAttribute('aria-label') || e.name || '').trim())
      .filter(t => t && t.length < 60)""")
    seen, out = set(), []
    for text in labels:
        text = " ".join(text.split())
        if text not in seen:
            seen.add(text)
            out.append(text)
    return out[:limit]


def _dates(raw_rows: list[dict]) -> list[str]:
    out = []
    for raw in raw_rows:
        try:
            out.append(parse_date(raw["date_text"]))
        except (ValueError, KeyError, TypeError):
            pass
    return sorted(d for d in out if d)


def probe(page: Page, what: str, raw_rows: list[dict]) -> None:
    try:
        dates = _dates(raw_rows)
        if dates:
            print(f"{what}: the list ended at {dates[0]} (oldest), newest {dates[-1]}; {len(raw_rows)} rows read.", flush=True)
        else:
            print(f"{what}: no rows read.", flush=True)
        print(f"{what} controls: " + " | ".join(visible_labels(page)), flush=True)
        print(f"(page saved to output/{dump(page, config.OUTPUT_DIR, 'view-' + what.lower().replace(' ', '-'))})", flush=True)
    except Exception as exc:                       # diagnostics only
        print(f"History probe failed for {what}: {type(exc).__name__}", flush=True)
