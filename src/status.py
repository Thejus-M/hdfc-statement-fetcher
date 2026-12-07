"""Progress file read by the Transactions widget (output/fetch-status.json):
the widget shows the QR popup while stage == "qr-ready", and the message
line otherwise. Written on every stage change, never read back here."""
from __future__ import annotations

from datetime import datetime

from . import config
from .guard import atomic_write_json

STATUS_PATH = config.OUTPUT_DIR / "fetch-status.json"


def card_label(tile: dict, index: int) -> str:
    """'MASTERCARD PLATINUM ••3303' — the one label used for a card everywhere
    in the progress text. Falls back to 'card N' / last4-less names."""
    name = " ".join((tile.get("name") or "").split()) or f"card {index + 1}"
    last4 = tile.get("last4") or ""
    return f"{name} ••{last4}" if last4 else name


def write(stage: str, message: str = "", qr: str = "", card: str = "", step: str = "",
          digits: int | None = None, auto: bool = False) -> None:
    """Written atomically, so the widget never reads a half-written file.
    `digits` is how many OTP boxes the widget shows; `auto` means the code
    comes from the SMS (clipboard), so the widget waits before it shows boxes."""
    status = {
        "stage": stage, "message": message, "qr": qr, "card": card, "step": step,
        "updated": datetime.now().isoformat(timespec="seconds"),
    }
    if digits is not None:
        status["digits"] = digits
    if auto:
        status["auto"] = True
    atomic_write_json(STATUS_PATH, status, mode=0o644)
