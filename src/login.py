"""Interactive QR-code login. Run standalone (`python -m src.login`) to
(re)establish a session, or import `ensure_logged_in` from the fetch scripts.
"""
from __future__ import annotations

import base64
import io
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import (
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from . import browser as browser_mod
from . import config
from . import status

# How long to wait for the post-QR-scan dashboard to load. Generous since a
# human needs time to physically open their phone and scan the code.
QR_LOGIN_TIMEOUT_MS = 240_000

# Present on every authenticated page captured so far (the "Cards" nav
# dropdown toggle) — used as the "login succeeded" signal instead of a
# human Enter press.
_DASHBOARD_READY_SELECTOR = "#bb-menu-header-cards-button"


def ensure_logged_in(playwright: Playwright) -> tuple[BrowserContext, Page]:
    """Opens a session (reusing a saved one if present). Always does the
    interactive QR wait on a brand-new session (no saved state yet) —
    the URL heuristic alone isn't trusted for that case, since a fresh
    unauthenticated browser landing anywhere unexpected must not be
    mistaken for "already logged in". Only skips the wait when a saved
    session exists AND the page doesn't look like a login page.
    """
    is_fresh_session = not config.SESSION_STATE_PATH.exists()
    status.write("opening-login", "Opening HDFC login…")
    context, page = browser_mod.open_context(playwright)
    page.goto(config.LOGIN_URL)
    page.wait_for_timeout(3000)  # let the SPA render (QR code, or dashboard if session is valid)

    # Best-effort: HDFC's real login page (confirmed from a captured debug
    # dump) has a plain #username field (aria-label "Enter Customer ID/User
    # ID"). Not required for QR login, but harmless to fill if provided.
    if config.CUSTOMER_ID:
        try:
            page.locator("#username").fill(config.CUSTOMER_ID, timeout=3000)
        except Exception:
            pass

    if is_fresh_session or browser_mod.looks_logged_out(page):
        qr_path = _show_qr_code(page)
        if qr_path:
            status.write("qr-ready", "Scan this QR with your HDFC app.", qr=str(qr_path))
        else:
            status.write("waiting-login", "Finish login in the browser window.")
        _interactive_qr_login(page)
        (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
        browser_mod.save_session(context)
    else:
        print("Reused saved session — already logged in.")

    return context, page


def _show_qr_code(page: Page) -> Path | None:
    """Clicks the desktop QR tile, then reads the QR that pops up
    (`img#qrImage`, a data-URL PNG). The code is decoded with zbarimg and
    re-drawn by _render_qr in the widget's theme colours (QR_FG / QR_BG env,
    set by the widget). Saved as output/qr.png — a login credential, so it's
    removed once login succeeds. Returns None if any step fails; the wait
    below still runs."""
    config.ensure_output_dir()
    (config.OUTPUT_DIR / "debug_login.html").write_text(page.content(), encoding="utf-8")

    tile = page.locator('.desktop-only .qr-container[role="button"]:visible')
    if tile.count() == 0:
        print("No visible desktop QR tile — assuming the QR is already showing.")
        return None
    try:
        tile.first.click(timeout=5000)
        qr_img = page.locator("img#qrImage:visible").first
        qr_img.wait_for(state="visible", timeout=15000)
    except PlaywrightTimeoutError:
        print("The QR didn't appear after clicking the QR tile.")
        return None

    src = qr_img.get_attribute("src") or ""
    if not src.startswith("data:image/png;base64,"):
        print("The QR image isn't an embedded PNG — can't read it.")
        return None
    raw_path = config.OUTPUT_DIR / "qr_raw.png"
    raw_path.write_bytes(base64.b64decode(src.split(",", 1)[1]))

    payload = _decode_qr(raw_path)
    raw_path.unlink(missing_ok=True)
    if not payload:
        print("Couldn't read the QR code from the image.")
        return None

    qr_path = config.OUTPUT_DIR / "qr.png"
    _render_qr(payload, qr_path)
    print(f"Saved the QR image to {qr_path}")
    return qr_path


def _decode_qr(image_path: Path) -> str:
    result = subprocess.run(
        ["zbarimg", "--quiet", "--raw", str(image_path)],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def _qr_matrix(payload: str) -> list[list[bool]]:
    """Module matrix (True = dark) at error correction H. qrencode renders a
    1px-per-module PNG with no margin; the matrix is read back from its pixels."""
    result = subprocess.run(
        ["qrencode", "-t", "PNG", "-s", "1", "-m", "0", "-l", "H", "-o", "-", payload],
        capture_output=True, check=True,
    )
    img = Image.open(io.BytesIO(result.stdout)).convert("RGBA").convert("L")
    if img.width != img.height:
        raise RuntimeError("qrencode returned a non-square matrix")
    px = img.load()
    return [[px[col, row] < 128 for col in range(img.width)] for row in range(img.height)]


# --- QR rendering -----------------------------------------------------------
# Dark-mode design (sample D, chosen by the user): a dark tile with light
# modules and red finder rings, and the HDFC icon in the centre. Most phone
# cameras read inverted codes, but a plain zbarimg read does not, so the
# tests invert the image before decoding.

_QR_DARK = (11, 22, 40)        # tile and centre plate
_QR_PALE = (214, 230, 247)     # modules
_QR_RED = (237, 35, 42)        # finder rings and icon brackets
_QR_BLUE = (0, 76, 143)        # icon centre square
_QR_OUTPUT_PX = 680            # approximate final side of qr.png
_QR_SUPERSAMPLE = 4            # draw at 4x, then downsample with a box filter (no overshoot)
_QR_QUIET_MODULES = 3          # dark margin around the code, in modules
_QR_ICON_FRACTION = 0.19       # centre plate side as a fraction of the code side


def _render_qr(payload: str, out_path: Path) -> None:
    """Writes the dark-mode QR PNG for `payload` to `out_path`."""
    matrix = _qr_matrix(payload)
    n = len(matrix)
    total = n + 2 * _QR_QUIET_MODULES
    m_final = max(1, round(_QR_OUTPUT_PX / total))
    m = m_final * _QR_SUPERSAMPLE
    side = total * m
    off = _QR_QUIET_MODULES * m

    canvas = Image.new("RGB", (side, side), _QR_DARK)
    draw = ImageDraw.Draw(canvas)

    finders = [(0, 0), (0, n - 7), (n - 7, 0)]

    def in_finder(row: int, col: int) -> bool:
        return any(fr <= row < fr + 7 and fc <= col < fc + 7 for fr, fc in finders)

    radius = int(0.3 * m)
    for row in range(n):
        for col in range(n):
            if not matrix[row][col] or in_finder(row, col):
                continue
            x0 = off + col * m
            y0 = off + row * m
            draw.rounded_rectangle((x0, y0, x0 + m - 1, y0 + m - 1), radius=radius, fill=_QR_PALE)

    for fr, fc in finders:
        x = off + fc * m
        y = off + fr * m
        draw.rounded_rectangle((x, y, x + 7 * m - 1, y + 7 * m - 1), radius=int(1.6 * m), fill=_QR_RED)
        draw.rounded_rectangle((x + m, y + m, x + 6 * m - 1, y + 6 * m - 1), radius=int(1.0 * m), fill=_QR_DARK)
        draw.rounded_rectangle((x + 2 * m, y + 2 * m, x + 5 * m - 1, y + 5 * m - 1), radius=int(0.7 * m), fill=_QR_RED)

    s_icon = int(_QR_ICON_FRACTION * n * m)
    cx = cy = side // 2
    draw.rounded_rectangle(
        (cx - s_icon // 2 - m, cy - s_icon // 2 - m, cx + s_icon // 2 + m, cy + s_icon // 2 + m),
        radius=int(0.2 * s_icon), fill=_QR_DARK,
    )
    _draw_hdfc_icon(draw, cx, cy, s_icon)

    canvas = canvas.resize((total * m_final, total * m_final), Image.BOX)
    canvas.save(out_path, format="PNG")


def _draw_hdfc_icon(d, cx, cy, s):
    """Four red L-brackets and a blue centre square, from the measured proportions."""
    x0, y0 = cx - s // 2, cy - s // 2
    a = int(0.45 * s); t = int(0.155 * s)
    for ox, oy, sx, sy in [(0,0,1,1),(1,0,-1,1),(0,1,1,-1),(1,1,-1,-1)]:
        X = x0 + ox * s; Y = y0 + oy * s
        # horizontal arm and vertical arm of each corner bracket
        xa = X if sx == 1 else X - 1
        d.rectangle((min(xa, xa + sx * a), Y if sy == 1 else Y - t, max(xa, xa + sx * a), (Y + t if sy == 1 else Y - 1)), fill=_QR_RED)
        d.rectangle((X if sx == 1 else X - t, Y if sy == 1 else Y - a, (X + t if sx == 1 else X - 1), (Y + a if sy == 1 else Y - 1)), fill=_QR_RED)
    b = int(0.367 * s)
    d.rectangle((cx - b // 2, cy - b // 2, cx + b // 2, cy + b // 2), fill=_QR_BLUE)


def _interactive_qr_login(page: Page) -> None:
    print()
    print("=" * 60)
    print("Scan the QR code in the browser window with your HDFC mobile app.")
    print("Waiting automatically for your dashboard to load...")
    print("=" * 60)

    try:
        # HDFC leaves its /auth/realms/ page for /retail-app/ the moment the
        # phone approves the scan. Report that straight away so the QR popup
        # drops at once, rather than waiting for the whole dashboard to load.
        page.wait_for_url(lambda url: "/retail-app/" in url, timeout=QR_LOGIN_TIMEOUT_MS)
        status.write("logged-in", "Logged in — reading your accounts…")
        page.wait_for_selector(_DASHBOARD_READY_SELECTOR, timeout=QR_LOGIN_TIMEOUT_MS)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError(
            f"Timed out after {QR_LOGIN_TIMEOUT_MS / 1000:.0f}s waiting for "
            f"the post-login dashboard ({_DASHBOARD_READY_SELECTOR!r} never "
            f"appeared). Current URL: {page.url!r}. Either the QR code "
            "wasn't scanned in time, or HDFC changed its post-login markup."
        ) from exc

    print("Dashboard detected — logged in.")


def main() -> None:
    with sync_playwright() as playwright:
        context, page = ensure_logged_in(playwright)
        print(f"Logged in. Current URL: {page.url}")
        context.close()


if __name__ == "__main__":
    main()
