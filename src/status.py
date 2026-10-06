"""Progress file read by the Transactions widget (output/fetch-status.json):
the widget shows the QR popup while stage == "qr-ready", and the message
line otherwise. Written on every stage change, never read back here."""
from __future__ import annotations

import json
from datetime import datetime

from . import config

STATUS_PATH = config.OUTPUT_DIR / "fetch-status.json"


def card_label(tile: dict, index: int) -> str:
    """'MASTERCARD PLATINUM ••3303' — the one label used for a card everywhere
    in the progress text. Falls back to 'card N' / last4-less names."""
    name = " ".join((tile.get("name") or "").split()) or f"card {index + 1}"
    last4 = tile.get("last4") or ""
    return f"{name} ••{last4}" if last4 else name


def write(stage: str, message: str = "", qr: str = "", card: str = "", step: str = "") -> None:
    config.ensure_output_dir()
    STATUS_PATH.write_text(
        json.dumps(
            {"stage": stage, "message": message, "qr": qr, "card": card, "step": step,
             "updated": datetime.now().isoformat(timespec="seconds")},
            indent=2,
        ),
        encoding="utf-8",
    )
