"""Interactive QR-code login. Run standalone (`python -m src.login`) to
(re)establish a session, or import `ensure_logged_in` from the fetch scripts.
"""
from __future__ import annotations

import base64
import io
import os
import random
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from . import browser as browser_mod
from . import config
from . import popups, status
from .guard import FetchError, dump, fail, first_line, mask_digits

# How long to wait for the post-QR-scan dashboard to load. Generous since a
# human needs time to physically open their phone and scan the code.
QR_LOGIN_TIMEOUT_MS = 240_000
# HDFC's QR session limit is 300 s; at most this many "Refresh QR" clicks.
MAX_QR_REFRESHES = 3
# After the scan: how long post-login pages/nags may take to reach the dashboard.
POST_LOGIN_TIMEOUT_S = 90

# Present on every authenticated page captured so far (the "Cards" nav
# dropdown toggle) — used as the "login succeeded" signal instead of a
# human Enter press.
_DASHBOARD_READY_SELECTOR = "#bb-menu-header-cards-button"


def ensure_logged_in(playwright: Playwright) -> tuple[Browser, BrowserContext, Page]:
    """Opens a fresh browser and logs in with a QR scan. A saved session is
    never reused: every run logs out at the end (which kills the session on
    HDFC's side), and HDFC force-logs-out on reload anyway."""
    config.SESSION_STATE_PATH.unlink(missing_ok=True)
    status.write("opening-login", "Opening HDFC login…")
    browser, context, page = browser_mod.open_context(playwright)
    try:
        _open_login_page(page)
        popups.check_login_blockers(page)
        popups.close_cookie_banner(page)
        qr_img = _open_qr(page)
        _interactive_qr_login(page, qr_img)
    except BaseException:
        (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
        _abandon_session(page)
        raise
    (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
    return browser, context, page


def _abandon_session(page: Page) -> None:
    """A run that stops after the QR was scanned leaves a live session on HDFC's side,
    and HDFC then refuses the next login with "another session is active" until
    that one times out. HDFC force-logs-out on a full page load (see main.py), so
    one load of the login page ends it. Best effort: never raises, never waits long."""
    with suppress(Exception):
        if "login-actions" in page.url or "/retail-app/" in page.url:
            page.goto(config.LOGIN_URL, wait_until="domcontentloaded", timeout=15_000)
            page.wait_for_timeout(1500)
            print("Ended the half-open HDFC session before closing.", flush=True)


def _open_login_page(page: Page) -> None:
    """Loads the login page (retrying network failures twice) and waits for
    the QR tile, the QR itself, or a blocking message."""
    for attempt, pause in enumerate((10, 30, None)):
        try:
            response = page.goto(config.LOGIN_URL, wait_until="domcontentloaded", timeout=45_000)
            if response is not None and response.status >= 400:
                raise FetchError(f"HDFC returned HTTP {response.status} (blocked or down). Try again later.")
            page.wait_for_selector(
                '.desktop-only .qr-container[role="button"]:visible, img#qrImage:visible, '
                "#bb-blackout-modal-body:visible, #anti-bot-error-modal-body:visible", timeout=30_000)
            return
        except PlaywrightTimeoutError:
            if pause is None:
                fail(page, config.OUTPUT_DIR, "login-page", "The HDFC login page didn't show the QR option")
        except PlaywrightError as exc:
            if pause is None:
                raise FetchError(f"Can't reach HDFC NetBanking ({first_line(exc, 80)}).")
        time.sleep(pause)


def _open_qr(page: Page):
    """Clicks the desktop QR tile (if the QR isn't already showing) and
    returns the QR image locator. The tile's click handler can be slow to
    attach, so a click that shows nothing is retried: a click after the page
    settles, then a reload of the login page and a click again (a reload is
    fine here: nothing is logged in yet). A person-paced pause sits between
    tries so the bank doesn't see a burst of requests."""
    qr_img = page.locator("img#qrImage:visible").first
    if qr_img.count():
        return qr_img
    for attempt in range(3):
        if attempt:
            time.sleep(random.uniform(4, 9))
            _open_login_page(page)
            popups.close_cookie_banner(page)
        with suppress(PlaywrightError):
            page.wait_for_load_state("networkidle", timeout=10_000)
        tile = page.locator('.desktop-only .qr-container[role="button"]:visible')
        if tile.count() == 0:
            fail(page, config.OUTPUT_DIR, "qr-tile", "HDFC's login page has no QR login option right now")
        tile.first.click(timeout=10_000)
        try:
            qr_img.wait_for(state="visible", timeout=15_000)
            return qr_img
        except PlaywrightTimeoutError:
            popups.check_login_blockers(page)
            print(f"The QR didn't appear (try {attempt + 1} of 3).", flush=True)
    fail(page, config.OUTPUT_DIR, "qr-image",
         "HDFC's page doesn't show the QR after 3 tries. HDFC may be limiting QR logins for a while: "
         "wait 15 to 30 minutes, check that the QR shows on now.hdfc.bank.in in a normal browser, then fetch again")


def _publish_qr(src: str) -> Path:
    """Saves the QR for the widget as output/qr.png (a login credential,
    removed once login ends). The code is decoded with zbarimg and redrawn by
    _render_qr in the widget's theme colours (QR_FG / QR_BG env); if that
    fails, HDFC's own QR image is saved as-is (still scannable). Written via
    a temp file so the widget never loads a half-written image."""
    config.ensure_output_dir()
    if not src.startswith("data:image/png;base64,"):
        raise FetchError("HDFC's QR image isn't in the expected format.")
    png = base64.b64decode(src.split(",", 1)[1])
    raw_path = config.OUTPUT_DIR / "qr_raw.png"
    tmp_path = config.OUTPUT_DIR / ".qr.png.tmp"
    qr_path = config.OUTPUT_DIR / "qr.png"
    try:
        raw_path.write_bytes(png)
        payload = _decode_qr(raw_path)
        if payload:
            _render_qr(payload, tmp_path)
        else:
            tmp_path.write_bytes(png)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Couldn't redraw the QR ({type(exc).__name__}); showing HDFC's own image.")
        tmp_path.write_bytes(png)
    finally:
        raw_path.unlink(missing_ok=True)
    os.replace(tmp_path, qr_path)
    if payload and (sys.stdout.isatty() or os.environ.get("HDFC_TERMINAL_QR") == "1"):
        _print_terminal_qr(payload)
    return qr_path


def _print_terminal_qr(payload: str) -> None:
    """Draws the QR in the terminal (two rows of modules per text line, with
    explicit black and white colours so it scans on a dark or a light theme).
    Printed again every time HDFC rotates the code. Never raises: the widget's
    qr.png is the main path."""
    try:
        art = subprocess.run(["qrencode", "-t", "ANSIUTF8", "-l", "L", "-m", "2", payload],
                             capture_output=True, text=True, check=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        print("Couldn't draw the QR here (is `qrencode` installed?). It is saved in output/qr.png.", flush=True)
        return
    print("\nScan this QR with your HDFC mobile app (a new one is drawn when HDFC refreshes it):\n", flush=True)
    print(art, flush=True)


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


AFTER_SCAN_LIMIT_S = 90          # how long HDFC may sit on its authenticate step after a scan


def _report_after_scan(page: Page) -> None:
    """Write what the page shows after a scan to the log and save the page, so a
    stuck login can be read instead of guessed. Page text only, digits masked."""
    try:
        text = " ".join(page.locator("body").inner_text(timeout=3000).split())
        buttons = page.evaluate("""() => [...document.querySelectorAll('button, a, input[type=submit]')]
            .filter(e => e.offsetParent !== null).map(e => (e.innerText || e.value || '').trim())
            .filter(t => t && t.length < 50)""")
        print("HDFC after the scan shows: " + mask_digits(text[:300]), flush=True)
        print("Buttons: " + " | ".join(dict.fromkeys(buttons))[:300], flush=True)
        print(f"(page saved to output/{dump(page, config.OUTPUT_DIR, 'after-scan')})", flush=True)
    except Exception as exc:
        print(f"Couldn't read the page after the scan ({type(exc).__name__}).", flush=True)


def _interactive_qr_login(page: Page, qr_img) -> None:
    """Shows the QR in the widget and waits for the phone to approve it.
    HDFC rotates the QR on a timer: each new image is re-published, and when
    the "Refresh QR Code" button appears it is clicked (a few times at most).
    Error and blocking messages stop the wait at once instead of after the
    timeout. After the scan, post-login nags are closed until the dashboard
    shows."""
    print("Scan the QR code with your HDFC mobile app. Waiting for the dashboard...")
    deadline = time.monotonic() + QR_LOGIN_TIMEOUT_MS / 1000
    last_src = None
    refreshes = 0
    after_scan_since = None       # when the page left the QR screen for HDFC's authenticate step
    after_scan_dumped = False
    while "/retail-app/" not in page.url:
        if time.monotonic() > deadline:
            raise FetchError(f"The QR wasn't scanned within {QR_LOGIN_TIMEOUT_MS // 60000} minutes. Fetch again.")
        popups.check_login_blockers(page)
        # After a scan HDFC moves to login-actions/authenticate. If it stays there it is
        # asking for something (a popup, a device check, a message) that this loop never
        # saw: it used to wait here in silence for four minutes with the QR still showing.
        if "login-actions/authenticate" in page.url:
            if after_scan_since is None:
                after_scan_since = time.monotonic()
                status.write("qr-scanned", "QR scanned. Waiting for HDFC to let you in…")
                print("QR scanned: HDFC is checking the login.", flush=True)
            with suppress(PlaywrightError):
                popups.dismiss(page)
            waited = time.monotonic() - after_scan_since
            if waited > 15 and not after_scan_dumped:
                after_scan_dumped = True
                _report_after_scan(page)
            if waited > AFTER_SCAN_LIMIT_S:
                fail(page, config.OUTPUT_DIR, "after-scan",
                     f"HDFC did not let you in {AFTER_SCAN_LIMIT_S} seconds after the QR was scanned")
        else:
            after_scan_since = None
        error = page.locator("#generalErrorMessage:visible")
        if error.count():
            header = page.locator("#generalErrorHeader").first.inner_text() if page.locator("#generalErrorHeader").count() else ""
            raise FetchError(f"HDFC login error: {' '.join((header + ' ' + error.first.inner_text()).split())[:120]}")
        if page.locator("#qrRefresh:visible").count():
            if refreshes >= MAX_QR_REFRESHES:
                raise FetchError("The QR expired without being scanned. Fetch again.")
            browser_mod.click_via_js(page, "#qrRefresh")
            refreshes += 1
        try:
            src = qr_img.get_attribute("src", timeout=1000) if qr_img.count() else None
        except PlaywrightError:
            src = None
        if src and src != last_src:
            last_src = src
            status.write("qr-ready", "Scan this QR with your HDFC app.", qr=str(_publish_qr(src)))
        page.wait_for_timeout(1000)

    (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
    status.write("logged-in", "Logged in — reading your accounts…")
    deadline = time.monotonic() + POST_LOGIN_TIMEOUT_S
    while not page.locator(_DASHBOARD_READY_SELECTOR).count():
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"Timed out after {POST_LOGIN_TIMEOUT_S}s waiting for the post-login dashboard "
                f"({_DASHBOARD_READY_SELECTOR!r} never appeared). Current URL: {page.url!r}.")
        popups.dismiss(page)  # password-expiry reminders, offers, KYC nags
        if browser_mod.looks_logged_out(page) and "/retail-app/" not in page.url:
            raise FetchError("HDFC returned to the login page right after the scan. Fetch again.")
        page.wait_for_timeout(1000)
    print("Dashboard detected — logged in.")


def main() -> None:
    with sync_playwright() as playwright:
        browser, context, page = ensure_logged_in(playwright)
        print(f"Logged in. Current URL: {page.url}")
        context.close()
        browser.close()


if __name__ == "__main__":
    main()
