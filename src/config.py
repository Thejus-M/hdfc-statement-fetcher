"""Environment/config loading — no secrets needed since login is QR-based."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "output"
SESSION_STATE_PATH = OUTPUT_DIR / "session_state.json"

load_dotenv(ROOT_DIR / ".env")

LOGIN_URL = os.environ.get("HDFC_LOGIN_URL", "https://now.hdfc.bank.in/")
SAVINGS_URL = os.environ.get(
    "HDFC_SAVINGS_URL", "https://now.hdfc.bank.in/retail-app/my-accounts/transactions"
)
CREDITCARD_URL = os.environ.get(
    "HDFC_CREDITCARD_URL",
    "https://now.hdfc.bank.in/retail-app/manage-cards/view-cc-summary/overview",
)
SAVINGS_ACCOUNT_ID = os.environ.get("HDFC_SAVINGS_ACCOUNT_ID", "")


def ensure_output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR
