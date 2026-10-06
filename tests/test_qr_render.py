"""The dark-mode login QR must decode, and must contain no white.

zbarimg does not read a light-on-dark code directly (verified), so each test
inverts the rendered image before decoding, which matches how a phone camera
reads an inverted code."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.login import _QR_DARK, _render_qr  # noqa: E402

PAYLOAD = (
    "https://mb-nextgen-retail.hdfcbank.com/content/dam/hdfc-bank-cms/"
    "assets/corebanking/mb/nolang/v1/kavach/app_download.htm"
)

pytestmark = pytest.mark.skipif(
    shutil.which("zbarimg") is None or shutil.which("qrencode") is None,
    reason="zbarimg and qrencode are required",
)


def _zbar_inverted(path: Path, tmp_path: Path) -> str:
    inverted = tmp_path / "inverted.png"
    ImageOps.invert(Image.open(path).convert("RGB")).save(inverted)
    result = subprocess.run(
        ["zbarimg", "--quiet", "--raw", str(inverted)],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def test_dark_render_decodes_exact_payload(tmp_path):
    out = tmp_path / "qr.png"
    _render_qr(PAYLOAD, out)
    assert _zbar_inverted(out, tmp_path) == PAYLOAD


def test_dark_render_decodes_at_widget_display_size(tmp_path):
    out = tmp_path / "qr.png"
    _render_qr(PAYLOAD, out)
    small = tmp_path / "small.png"
    Image.open(out).convert("RGB").resize((200, 200), Image.NEAREST).save(small)
    assert _zbar_inverted(small, tmp_path) == PAYLOAD


def test_dark_render_has_no_white(tmp_path):
    out = tmp_path / "qr.png"
    _render_qr(PAYLOAD, out)
    pixels = Image.open(out).convert("RGB").getdata()
    assert not any(min(p) > 240 for p in pixels)
    assert Image.open(out).convert("RGB").getpixel((2, 2)) == _QR_DARK
