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
    "https://now.hdfc.bank.in/retail-app/manage-cards/card-summary/credit-card",
)
SAVINGS_ACCOUNT_ID = os.environ.get("HDFC_SAVINGS_ACCOUNT_ID", "")
CUSTOMER_ID = os.environ.get("HDFC_CUSTOMER_ID", "")  # optional; QR login doesn't need it
# Password login (customer ID, password, SMS OTP). Used when both are set;
# without them the QR login is used. HDFC_USERNAME falls back to HDFC_CUSTOMER_ID.
USERNAME = os.environ.get("HDFC_USERNAME", "") or CUSTOMER_ID
PASSWORD = os.environ.get("HDFC_PASSWORD", "")
PASSWORD_LOGIN = bool(USERNAME and PASSWORD)


def ensure_output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR


def set_env_var(key: str, value: str) -> None:
    """Writes/updates one KEY=value line in .env, creating it from
    .env.example first if it doesn't exist yet. Used to persist things we
    can only discover live (e.g. the account id from a post-login redirect)
    so the next run doesn't need to rediscover them.
    """
    env_path = ROOT_DIR / ".env"
    example_path = ROOT_DIR / ".env.example"
    if not env_path.exists() and example_path.exists():
        env_path.write_text(example_path.read_text(encoding="utf-8"), encoding="utf-8")

    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    prefix = f"{key}="
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")

    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value  # keep the running process in sync too
    print(f"Saved {key}={value} to .env for next time.")
