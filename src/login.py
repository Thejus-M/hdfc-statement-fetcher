"""Interactive QR-code login. Run standalone (`python -m src.login`) to
(re)establish a session, or import `ensure_logged_in` from the fetch scripts.
"""
from __future__ import annotations

import base64
import io
import os
import random
import re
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
from .guard import ActionNeeded, FetchError, dump, drain_stdin, fail, first_line, mask_digits, read_clipboard, read_otp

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
    """Opens a fresh browser and logs in: with the customer ID, password and
    SMS OTP when both are in .env, else with a QR scan. A saved session is
    never reused: every run logs out at the end (which kills the session on
    HDFC's side), and HDFC force-logs-out on reload anyway."""
    config.SESSION_STATE_PATH.unlink(missing_ok=True)
    status.write("opening-login", "Opening HDFC login…")
    browser, context, page = browser_mod.open_context(playwright)
    global _otp_requested
    _otp_requested = False
    try:
        if config.PASSWORD_LOGIN:
            try:
                _password_login(page)
            except ActionNeeded:
                raise                        # a refused password, a block or a CAPTCHA: no second login
            except FetchError as exc:
                if _otp_requested:
                    raise                    # the OTP was sent: a second login would send another
                print(f"Password login stopped before the OTP ({first_line(exc, 120)}). Using the QR code.", flush=True)
                _qr_login(page)
        else:
            _qr_login(page)
    except BaseException:
        (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
        _abandon_session(page)
        raise
    (config.OUTPUT_DIR / "qr.png").unlink(missing_ok=True)
    return browser, context, page


def _qr_login(page: Page) -> None:
    """Logs in with the QR code in the HDFC mobile app."""
    _open_login_page(page)
    popups.check_login_blockers(page)
    popups.close_cookie_banner(page)
    qr_img = _open_qr(page)
    _interactive_qr_login(page, qr_img)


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
    _wait_for_dashboard(page)


def _wait_for_dashboard(page: Page) -> None:
    """Waits for the dashboard after a login step, closing post-login nags on the way."""
    status.write("logged-in", "Logged in — reading your accounts…")
    deadline = time.monotonic() + POST_LOGIN_TIMEOUT_S
    while not page.locator(_DASHBOARD_READY_SELECTOR).count():
        if time.monotonic() > deadline:
            raise RuntimeError(
                f"Timed out after {POST_LOGIN_TIMEOUT_S}s waiting for the post-login dashboard "
                f"({_DASHBOARD_READY_SELECTOR!r} never appeared). Current URL: {page.url!r}.")
        popups.dismiss(page)  # password-expiry reminders, offers, KYC nags
        if browser_mod.looks_logged_out(page) and "/retail-app/" not in page.url:
            raise FetchError("HDFC returned to the login page right after the password or OTP step. Fetch again.")
        page.wait_for_timeout(1000)
    print("Dashboard detected — logged in.")


# --- customer ID, password and SMS OTP ----------------------------------------
# Used when HDFC_USERNAME and HDFC_PASSWORD are set in .env. The login form ids
# come from output/debug_login.html. The channel popup and the OTP box follow
# the same markup and are not yet confirmed by a live run: a failed step saves
# its page to output/ for checking.

USERNAME_INPUT = "#username"
PASSWORD_INPUT = "#password"
LOGIN_BUTTON = "#kc-login"
# "Please verify yourself / Get an OTP using:". HDFC keeps a hidden template
# (#mfa-channel-selection-modal-body[hidden]) and shows a copy in #bb-alert-dialog,
# so ids repeat: always use the visible match.
CHANNEL_OPTIONS = "#channel-selection-options"
SMS_ONLY_RADIO = "#channel-SMS"                       # value=SMS; #channel-BOTH is SMS and email
SMS_ONLY_LABEL = 'label[for="channel-SMS"]'
GET_OTP_BUTTON = "#mfa-get-otp-btn"
OTP_INPUT = "#otpValue"
OTP_SUBMIT_BUTTON = "#otp-submit-btn"
LOGIN_ERRORS = "#login-errors:visible, #password-errors:visible, #generalErrorMessage:visible"
OTP_DIGITS = 6
MAX_WRONG_OTPS = 3
OTP_WAIT_S = 300


def _visible(page: Page, selector: str):
    """The first visible match of `selector`, or None. HDFC repeats ids (a hidden
    template and a visible copy), so the first match is often the hidden one."""
    loc = page.locator(selector)
    for i in range(loc.count()):
        with suppress(PlaywrightError):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    return None


def _shown(page: Page, selector: str) -> bool:
    return _visible(page, selector) is not None


def _wait_visible(page: Page, selector: str, timeout_s: float):
    """The first visible match of `selector` within `timeout_s` seconds, or None."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found = _visible(page, selector)
        if found is not None:
            return found
        page.wait_for_timeout(300)
    return None


def _open_password_page(page: Page) -> None:
    """Loads the login page and waits for the customer ID box."""
    page.goto(config.LOGIN_URL, wait_until="domcontentloaded", timeout=45_000)
    try:
        page.locator(USERNAME_INPUT).wait_for(state="visible", timeout=30_000)
    except PlaywrightTimeoutError:
        popups.check_login_blockers(page)
        fail(page, config.OUTPUT_DIR, "login-page", "The HDFC login form didn't show")


# The Kavach verification popup (after the password): App Notification is the
# default and is never clicked, because it sends a prompt to the HDFC app and waits there.
KAVACH_POPUP = "#bb-alert-dialog"                      # "Verify It's You" (the saved page: role=alertdialog)
KAVACH_OTHER_METHOD = "#accordion-toggle-btn"          # "OR verify using other method" (its container starts hidden)
AUTHENTICATOR_ITEMS = "#accordion-authenticator-list > *, #authenticator-list > *"  # filled by JavaScript: "OTP Send Now"
# Set once HDFC has been asked for an OTP. After that a failure must not start a second login.
_otp_requested = False


def _kavach_showing(page: Page) -> bool:
    """True while HDFC's "Verify It's You" popup is on screen."""
    dialog = page.locator(KAVACH_POPUP)
    if dialog.count() == 0 or not dialog.first.is_visible():
        return False
    return bool(re.search(r"Verify It.s You|other method|App Notification", dialog.first.inner_text(), re.I))


def _pick_sms_only(labels: list[str]) -> int | None:
    """Index of the SMS-only option. None when only "SMS and email" (or no SMS) is offered."""
    for i, text in enumerate(labels):
        lowered = text.lower()
        if "sms" in lowered and "mail" not in lowered:
            return i
    return None


def _password_login(page: Page) -> None:
    """Types the customer ID and password once (a wrong password stops the run,
    so the account is not locked), picks OTP and SMS only, and types the OTP."""
    _open_password_page(page)
    popups.check_login_blockers(page)
    popups.close_cookie_banner(page)
    status.write("logging-in", "Typing your HDFC customer ID and password…")
    page.locator(USERNAME_INPUT).press_sequentially(config.USERNAME, delay=random.uniform(60, 140))
    page.wait_for_timeout(random.uniform(400, 900))
    page.locator(PASSWORD_INPUT).press_sequentially(config.PASSWORD, delay=random.uniform(60, 140))
    page.wait_for_timeout(random.uniform(400, 900))
    # What the clipboard holds before HDFC sends the OTP: a code there now is not this login's.
    baseline = re.sub(r"\s", "", read_clipboard())
    page.locator(LOGIN_BUTTON).click()
    for _ in range(3):                      # Kavach popup, then at most one more screen
        step = _after_password(page)
        if step == "home":
            _wait_for_dashboard(page)
            return
        if step != "kavach":
            break
        _choose_otp_method(page)
    _choose_sms_channel(page)
    _enter_otp(page, baseline)
    _wait_for_dashboard(page)


def _after_password(page: Page) -> str:
    """"kavach" for the verification popup, "otp" or "channel" when HDFC asks for an OTP,
    "home" when it lets the user in. Stops at once when HDFC refuses the customer ID or password."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        popups.check_login_blockers(page)
        if "/retail-app/" in page.url:
            return "home"
        if _shown(page, OTP_INPUT):
            return "otp"
        if _shown(page, CHANNEL_OPTIONS):
            return "channel"
        if _kavach_showing(page):
            return "kavach"
        if page.locator(LOGIN_ERRORS).count():
            raise ActionNeeded("HDFC refused the customer ID or password in .env. "
                               "Stopped after one try so the account doesn't lock.")
        page.wait_for_timeout(500)
    fail(page, config.OUTPUT_DIR, "after-password", "No OTP screen appeared after the password")


def _choose_otp_method(page: Page) -> None:
    """Opens "OR verify using other method" in the Kavach popup and picks the OTP item.
    Waits for the next screen (SMS channel popup or OTP box) before it returns."""
    dump(page, config.OUTPUT_DIR, "kavach-popup")  # before the choice, for checking
    # The page has two copies of this id; only the visible one is on screen.
    toggle = page.locator(f"{KAVACH_OTHER_METHOD}:visible").first
    try:
        toggle.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError:
        fail(page, config.OUTPUT_DIR, "kavach-other", "HDFC's popup has no 'other method' option")
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    items = page.locator(AUTHENTICATOR_ITEMS).filter(has_text=re.compile(r"otp", re.I))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        for i in range(items.count()):
            if items.nth(i).is_visible():
                items.nth(i).click()
                print("Chose OTP in HDFC's verification popup.", flush=True)
                _wait_for_next_screen(page)
                return
        page.wait_for_timeout(300)
    fail(page, config.OUTPUT_DIR, "kavach-otp", "HDFC's verification popup has no OTP option")


def _wait_for_next_screen(page: Page) -> None:
    """Waits until the SMS channel popup or the OTP box shows (15 s)."""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _shown(page, CHANNEL_OPTIONS) or _shown(page, OTP_INPUT):
            return
        page.wait_for_timeout(300)
    seen = "the Verify It's You popup" if _kavach_showing(page) else "no known screen"
    fail(page, config.OUTPUT_DIR, "after-otp-method",
         f"HDFC did not show the SMS option or the OTP box after OTP was chosen (it shows {seen})")


def _choose_sms_channel(page: Page) -> None:
    """Picks "SMS Mobile number …" (SMS only, never SMS and email) in HDFC's
    "Get an OTP using:" popup and presses Get OTP."""
    global _otp_requested
    if not _shown(page, CHANNEL_OPTIONS):
        _otp_requested = True               # HDFC sent the OTP without asking
        return
    dump(page, config.OUTPUT_DIR, "channel-popup")  # before the choice, for checking
    label = _visible(page, SMS_ONLY_LABEL)
    if label is not None:
        label.click()
        radio = _visible(page, SMS_ONLY_RADIO) or page.locator(SMS_ONLY_RADIO).last
        with suppress(PlaywrightError):
            if not radio.is_checked():
                radio.check(force=True)
    else:
        # No #channel-SMS: read each visible radio's label text instead.
        radios = page.locator(f"{CHANNEL_OPTIONS} input[type=radio]")
        shown = [radios.nth(i) for i in range(radios.count()) if radios.nth(i).is_visible()
                 or _shown(page, f'label[for="{radios.nth(i).get_attribute("id")}"]')]
        labels = [r.evaluate("e => (document.querySelector(`label[for='${e.id}']`) || e.closest('label') "
                             "|| e.parentElement).innerText") for r in shown]
        index = _pick_sms_only(labels)
        if index is None:
            fail(page, config.OUTPUT_DIR, "channel-sms",
                 "HDFC's popup has no SMS-only option (" + " | ".join(labels)[:120] + ")")
        shown[index].check(force=True)
    button = _wait_visible(page, GET_OTP_BUTTON, 10)
    if button is None:
        fail(page, config.OUTPUT_DIR, "get-otp", "HDFC's Get OTP button did not show")
    page.wait_for_timeout(random.uniform(300, 700))
    button.click()
    _otp_requested = True
    print("Asked HDFC for the OTP by SMS only.", flush=True)


def _enter_otp(page: Page, baseline: str) -> None:
    """Shows the OTP prompt, types the code (typed or from the SMS clipboard)
    and submits it. At most MAX_WRONG_OTPS wrong codes."""
    box = _wait_visible(page, OTP_INPUT, 30)
    if box is None:
        fail(page, config.OUTPUT_DIR, "otp-page", "HDFC's OTP box did not appear")
    print("OTP page saved:", dump(page, config.OUTPUT_DIR, "otp-page"), flush=True)  # before any digit is typed
    wrong = 0
    message = "Enter the OTP sent to your mobile by SMS."
    auto_note = " It fills in by itself when the SMS arrives."
    while True:
        status.write("otp-needed", message + auto_note, digits=OTP_DIGITS, auto=True)
        print(message, flush=True)
        drain_stdin()
        otp, source = read_otp("HDFC OTP: ", OTP_DIGITS, OTP_WAIT_S, baseline)
        if otp is None:
            raise FetchError(f"No OTP came within {OTP_WAIT_S // 60} minutes.")
        if source == "clipboard":
            print("OTP taken from the clipboard (sms-otp-clip).", flush=True)
            status.write("otp-filled", "OTP filled in from the SMS.")
        # A code that fails must not be picked up again from the clipboard.
        baseline = otp if source == "clipboard" else (re.sub(r"\s", "", read_clipboard()) or baseline)
        if not otp.isdigit() or len(otp) != OTP_DIGITS:
            message = f"Enter the {OTP_DIGITS}-digit OTP. The last entry was empty or not {OTP_DIGITS} digits."
            continue
        print(f"OTP received from the {source}; typing it.", flush=True)
        box.press_sequentially(otp, delay=random.uniform(60, 140))
        del otp
        submit = _visible(page, OTP_SUBMIT_BUTTON)
        try:
            if submit is None:
                raise PlaywrightTimeoutError("no visible Submit button")
            submit.click(timeout=10_000)
        except PlaywrightTimeoutError:
            box.press("Enter")              # no Submit button, or it stayed disabled: Enter submits too
        status.write("otp-checking", "Checking the OTP…")
        result = _otp_result(page)
        if result == "ok":
            return
        if result == "unknown":
            fail(page, config.OUTPUT_DIR, "after-otp", "HDFC did not confirm the OTP. Fetch again")
        box.fill("")
        wrong += 1
        if wrong >= MAX_WRONG_OTPS:
            raise ActionNeeded("Too many wrong codes; HDFC may block the login. Wait a while, then fetch again.")
        message = "That code was refused. Enter the new code."


def _otp_result(page: Page) -> str:
    """"ok" once HDFC lets the user in, "wrong" when the code box stays with an
    error, "unknown" after 45 s with neither."""
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        popups.check_login_blockers(page)
        if "/retail-app/" in page.url or page.locator(_DASHBOARD_READY_SELECTOR).count():
            return "ok"
        if _shown(page, OTP_INPUT) and page.locator(LOGIN_ERRORS).count():
            return "wrong"
        page.wait_for_timeout(500)
    return "unknown"


def main() -> None:
    with sync_playwright() as playwright:
        browser, context, page = ensure_logged_in(playwright)
        print(f"Logged in. Current URL: {page.url}")
        context.close()
        browser.close()


if __name__ == "__main__":
    main()
