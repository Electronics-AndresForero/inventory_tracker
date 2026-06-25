"""Central configuration for the classroom inventory kiosk.

All tunable constants live here so the rest of the codebase never hard-codes
paths, domains, or magic numbers. Values can be overridden via a local `.env`
file (loaded automatically) which is handy for swapping the camera index or
the loan period without touching source.
"""

from __future__ import annotations

import os
from pathlib import Path

try:
    # Optional: lets you keep machine-specific overrides out of git.
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - dotenv is optional at runtime.
    pass


# --------------------------------------------------------------------------- #
# Filesystem layout
# --------------------------------------------------------------------------- #
BASE_DIR: Path = Path(__file__).resolve().parent
DATA_DIR: Path = BASE_DIR / "data"
DB_PATH: Path = Path(os.getenv("INVENTORY_DB_PATH", DATA_DIR / "inventory.db"))

# Gmail OAuth artifacts. `credentials.json` is downloaded from Google Cloud
# Console; `token.json` is generated on first successful authentication.
CREDENTIALS_PATH: Path = Path(
    os.getenv("GMAIL_CREDENTIALS_PATH", BASE_DIR / "credentials.json")
)
TOKEN_PATH: Path = Path(os.getenv("GMAIL_TOKEN_PATH", BASE_DIR / "token.json"))


# --------------------------------------------------------------------------- #
# Business rules
# --------------------------------------------------------------------------- #
EMAIL_DOMAIN: str = os.getenv("SCHOOL_EMAIL_DOMAIN", "@marymount.edu.co")
LOAN_PERIOD_DAYS: int = int(os.getenv("LOAN_PERIOD_DAYS", "3"))

# Friendly name shown in outgoing email "From" headers and receipt bodies.
KIOSK_DISPLAY_NAME: str = os.getenv(
    "KIOSK_DISPLAY_NAME", "Marymount D&T Inventory Kiosk"
)


# --------------------------------------------------------------------------- #
# Gmail API
# --------------------------------------------------------------------------- #
# `gmail.send` is the least-privilege scope: it can send mail but cannot read
# the user's inbox. If you change scopes you must delete token.json and re-auth.
GMAIL_SCOPES: list[str] = ["https://www.googleapis.com/auth/gmail.send"]

# "me" is a special Gmail API alias for the authenticated account.
SENDER_ADDRESS: str = os.getenv("GMAIL_SENDER", "me")


# --------------------------------------------------------------------------- #
# Camera / scanning behaviour
# --------------------------------------------------------------------------- #
CAMERA_INDEX: int = int(os.getenv("CAMERA_INDEX", "0"))

# After a successful decode we ignore the *same* barcode for this many seconds
# so a single item lingering in frame is not scanned dozens of times.
SCAN_COOLDOWN_SECONDS: float = float(os.getenv("SCAN_COOLDOWN_SECONDS", "5.0"))

# Frame capture resolution. The Pi 3B+ struggles above 1280x720 with pyzbar in
# the loop, so keep it modest.
FRAME_WIDTH: int = int(os.getenv("FRAME_WIDTH", "1280"))
FRAME_HEIGHT: int = int(os.getenv("FRAME_HEIGHT", "720"))

# Set to "1" to open a live OpenCV preview window (requires non-headless
# opencv-python and a desktop session / X forwarding). Defaults off for SSH.
SHOW_PREVIEW: bool = os.getenv("SHOW_PREVIEW", "0") == "1"

# Checkout prompt style: "cli" reads from the terminal (input()), "gui" pops a
# Tkinter window (better for a touchscreen / systemd service with no TTY).
PROMPT_MODE: str = os.getenv("PROMPT_MODE", "cli").strip().lower()
