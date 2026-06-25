"""Gmail API wrapper for sending checkout receipts and due reminders.

Authentication uses OAuth 2.0 "installed app" flow:

1. On first run the user is sent through the browser consent screen
   (``InstalledAppFlow``) and a refresh token is cached in ``token.json``.
2. On every subsequent run the cached token is loaded and silently refreshed,
   so the kiosk runs unattended.

Because the Pi is usually headless / accessed over SSH, the flow is started
with ``run_console()`` semantics where possible (see ``authenticate``): you
copy a URL to a browser on your laptop and paste back the code. Run the
``authenticate`` helper once *interactively* before deploying the daemon.

Only the ``gmail.send`` scope is requested (least privilege).
"""

from __future__ import annotations

import base64
import logging
from email.message import EmailMessage
from typing import TYPE_CHECKING, Final

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import config

if TYPE_CHECKING:
    from database import DueTransaction

logger = logging.getLogger(__name__)


class EmailServiceError(RuntimeError):
    """Raised when the Gmail API cannot be reached or a send fails."""


class GmailService:
    """Thin, reusable client around the Gmail ``users.messages.send`` endpoint."""

    def __init__(self) -> None:
        self._service = None  # Lazily built googleapiclient Resource.

    # ------------------------------------------------------------------ #
    # Auth
    # ------------------------------------------------------------------ #
    def _load_credentials(self) -> Credentials:
        creds: Credentials | None = None

        if config.TOKEN_PATH.exists():
            creds = Credentials.from_authorized_user_file(
                str(config.TOKEN_PATH), config.GMAIL_SCOPES
            )

        if creds and creds.valid:
            return creds

        # Try a silent refresh before falling back to interactive consent.
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                self._persist_token(creds)
                return creds
            except Exception as exc:  # google.auth.exceptions.RefreshError, etc.
                logger.warning("Token refresh failed, re-authenticating: %s", exc)

        return self._run_interactive_flow()

    def _run_interactive_flow(self) -> Credentials:
        if not config.CREDENTIALS_PATH.exists():
            raise EmailServiceError(
                f"Missing OAuth client secrets at {config.CREDENTIALS_PATH}. "
                "Download it from Google Cloud Console (see README)."
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(config.CREDENTIALS_PATH), config.GMAIL_SCOPES
        )
        # run_local_server works when you can reach the Pi's browser/port; for a
        # purely headless box use SSH port-forwarding (see README) or run this
        # one-off step on a machine with a browser using the same credentials.
        creds = flow.run_local_server(port=0, open_browser=False)
        self._persist_token(creds)
        return creds

    @staticmethod
    def _persist_token(creds: Credentials) -> None:
        config.TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
        logger.info("Saved OAuth token to %s", config.TOKEN_PATH)

    def _ensure_service(self):
        if self._service is None:
            creds = self._load_credentials()
            # cache_discovery=False avoids a noisy warning on read-only filesystems.
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    def authenticate(self) -> None:
        """Force credential resolution now (useful as a one-off setup step)."""
        self._ensure_service()
        logger.info("Gmail authentication OK.")

    # ------------------------------------------------------------------ #
    # Sending
    # ------------------------------------------------------------------ #
    def send_email(self, *, to: str, subject: str, body: str) -> str:
        """Send a plain-text email and return the Gmail message id.

        Raises
        ------
        EmailServiceError
            If the API call fails for any reason.
        """
        service = self._ensure_service()

        message = EmailMessage()
        message.set_content(body)
        message["To"] = to
        message["From"] = config.SENDER_ADDRESS
        message["Subject"] = subject

        encoded = base64.urlsafe_b64encode(message.as_bytes()).decode()
        try:
            sent = (
                service.users()
                .messages()
                .send(userId=config.SENDER_ADDRESS, body={"raw": encoded})
                .execute()
            )
        except HttpError as exc:
            raise EmailServiceError(f"Gmail API rejected message to {to}: {exc}") from exc
        except Exception as exc:  # network errors, transport failures, etc.
            raise EmailServiceError(f"Failed to send message to {to}: {exc}") from exc

        message_id = str(sent.get("id", "unknown"))
        logger.info("Sent email to %s (id=%s)", to, message_id)
        return message_id

    # ------------------------------------------------------------------ #
    # Domain-specific convenience methods
    # ------------------------------------------------------------------ #
    def send_checkout_receipt(self, tx: DueTransaction) -> str:
        subject = f"Checkout receipt: {tx.item_name}"
        body = _RECEIPT_TEMPLATE.format(
            kiosk=config.KIOSK_DISPLAY_NAME,
            item_name=tx.item_name,
            barcode=tx.barcode,
            checkout_date=tx.checkout_date,
            due_date=tx.due_date,
            tx_id=tx.transaction_id,
        )
        return self.send_email(to=tx.student_email, subject=subject, body=body)

    def send_due_reminder(self, tx: DueTransaction) -> str:
        subject = f"Reminder: {tx.item_name} is due tomorrow ({tx.due_date})"
        body = _REMINDER_TEMPLATE.format(
            kiosk=config.KIOSK_DISPLAY_NAME,
            item_name=tx.item_name,
            barcode=tx.barcode,
            checkout_date=tx.checkout_date,
            due_date=tx.due_date,
        )
        return self.send_email(to=tx.student_email, subject=subject, body=body)


_RECEIPT_TEMPLATE: Final[str] = """\
Hi,

This confirms you have checked out the following item from the D&T classroom:

  Item:        {item_name}
  Barcode:     {barcode}
  Checked out: {checkout_date}
  Due back:    {due_date}

Please return it on or before the due date. Reply to this email if anything
looks wrong.

Receipt #{tx_id}
-- {kiosk}
"""

_REMINDER_TEMPLATE: Final[str] = """\
Hi,

This is a friendly reminder that the following item is due back TOMORROW:

  Item:        {item_name}
  Barcode:     {barcode}
  Checked out: {checkout_date}
  Due back:    {due_date}

Please bring it to the D&T classroom before the end of the day.

-- {kiosk}
"""


if __name__ == "__main__":
    # One-off: `python email_service.py` runs the consent flow and caches a token.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    GmailService().authenticate()
    print("Gmail credentials are ready (token.json written).")
