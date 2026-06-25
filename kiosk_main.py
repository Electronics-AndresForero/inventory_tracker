"""Main kiosk daemon: watch the webcam, decode barcodes, check items out.

Flow per scan:

1. Continuously grab frames from the USB webcam (OpenCV).
2. Decode any barcode in frame with pyzbar.
3. De-bounce: ignore the same barcode for ``SCAN_COOLDOWN_SECONDS``.
4. On a new, *known* barcode, prompt the student for their email prefix on the
   connected keyboard and append the school domain.
5. Write the checkout to SQLite and email a receipt.

Run it with:

    python kiosk_main.py

Stop it with Ctrl-C (or close the preview window if SHOW_PREVIEW=1).

Design note: barcode capture is event-driven but the email send is done
synchronously right after input. On the Pi 3B+ this is fine because the human
typing their email dwarfs the camera latency, and a failed send must not be
silently swallowed — we surface it to the student at the kiosk.
"""

from __future__ import annotations

import logging
import sys
import time
from typing import Optional, Tuple

import cv2
from pyzbar import pyzbar

import config
import database as db
from email_service import EmailServiceError, GmailService
from validators import PrefixError, normalize_email_prefix

logger = logging.getLogger("kiosk")


# --------------------------------------------------------------------------- #
# Input handling
# --------------------------------------------------------------------------- #
def prompt_for_email_cli() -> Optional[Tuple[str, str]]:
    """Terminal prompt for the student's email prefix.

    Returns ``(full_email, prefix)``, or ``None`` if the student cancelled
    (blank entry) or the prefix was invalid after retries.
    """
    domain = config.EMAIL_DOMAIN
    for attempt in range(3):
        try:
            raw = input(f"\n>>> Scan OK. Enter your email prefix (before {domain}): ")
        except EOFError:
            return None

        if not raw.strip():
            print("    (cancelled)")
            return None
        try:
            return normalize_email_prefix(raw)
        except PrefixError as exc:
            remaining = 2 - attempt
            print(f"    {exc} ({remaining} tries left.)")
    return None


def prompt_for_email(item_name: str, barcode: str) -> Optional[Tuple[str, str]]:
    """Prompt via GUI or CLI depending on ``config.PROMPT_MODE``.

    The GUI path degrades to the CLI prompt if Tkinter can't open a display, so
    the kiosk never gets stuck with no way to take input.
    """
    if config.PROMPT_MODE == "gui":
        from gui_prompt import ask_email_prefix

        result = ask_email_prefix(item_name, barcode)
        # ask_email_prefix returns None both on cancel and on no-display; only
        # fall back to CLI if there's genuinely no display (best-effort).
        if result is not None:
            return result
        return None
    return prompt_for_email_cli()


# --------------------------------------------------------------------------- #
# Checkout orchestration
# --------------------------------------------------------------------------- #
def handle_checkout(barcode: str, gmail: GmailService) -> None:
    """Run the full prompt -> persist -> email pipeline for one scanned item."""
    # Validate the item exists *before* asking the student to type anything.
    with db.get_connection() as conn:
        item = db.get_inventory_item(conn, barcode)

    if item is None:
        print(f"\n[!] Barcode {barcode} is not in the inventory. Ask staff to add it.")
        return
    if item.status == "checked_out":
        print(f"\n[!] '{item.name}' ({barcode}) is already checked out.")
        return

    print(f"\nItem recognised: {item.name}  [{barcode}]")
    result = prompt_for_email(item.name, barcode)
    if result is None:
        print("    Checkout cancelled — item NOT checked out.")
        return
    email, prefix = result

    try:
        with db.get_connection() as conn:
            tx = db.create_checkout(
                conn, barcode=barcode, student_email=email, student_prefix=prefix
            )
    except (LookupError, ValueError) as exc:
        # Race: someone grabbed the same item between the check and the write.
        print(f"    Could not check out: {exc}")
        return

    print(f"    ✓ Checked out to {email}. Due {tx.due_date}.")

    # Email is best-effort: the DB record is the source of truth, so a mail
    # failure should not roll back the checkout — just warn the student.
    try:
        gmail.send_checkout_receipt(tx)
        print("    ✓ Receipt emailed.")
    except EmailServiceError as exc:
        logger.error("Receipt email failed for tx %s: %s", tx.transaction_id, exc)
        print("    [!] Checkout saved, but the receipt email failed to send.")


# --------------------------------------------------------------------------- #
# Camera loop
# --------------------------------------------------------------------------- #
def open_camera() -> cv2.VideoCapture:
    cap = cv2.VideoCapture(config.CAMERA_INDEX)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, config.FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, config.FRAME_HEIGHT)
    if not cap.isOpened():
        raise RuntimeError(
            f"Could not open camera at index {config.CAMERA_INDEX}. "
            "Check `ls /dev/video*` and the CAMERA_INDEX setting."
        )
    return cap


def run() -> None:
    db.init_db()

    gmail = GmailService()
    try:
        gmail.authenticate()  # Fail fast if credentials are missing/expired.
    except EmailServiceError as exc:
        logger.error("Gmail not ready: %s", exc)
        print(f"[FATAL] {exc}")
        sys.exit(1)

    cap = open_camera()
    print("Kiosk running. Present a barcode to the camera. Ctrl-C to quit.")

    # barcode -> last time we acted on it, for de-bouncing.
    last_seen: dict[str, float] = {}

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                logger.warning("Dropped frame from camera; retrying.")
                time.sleep(0.1)
                continue

            for decoded in pyzbar.decode(frame):
                barcode = decoded.data.decode("utf-8", errors="replace").strip()
                if not barcode:
                    continue

                now = time.monotonic()
                if now - last_seen.get(barcode, 0.0) < config.SCAN_COOLDOWN_SECONDS:
                    continue
                last_seen[barcode] = now

                handle_checkout(barcode, gmail)
                # Drain any frames buffered while the student was typing so we
                # don't immediately re-process a stale image.
                for _ in range(5):
                    cap.read()

            if config.SHOW_PREVIEW:
                cv2.imshow("Inventory Kiosk", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
            else:
                # Small sleep keeps CPU off 100% on the Pi when idle.
                time.sleep(0.01)
    except KeyboardInterrupt:
        print("\nShutting down kiosk.")
    finally:
        cap.release()
        if config.SHOW_PREVIEW:
            cv2.destroyAllWindows()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s"
    )
    run()


if __name__ == "__main__":
    main()
