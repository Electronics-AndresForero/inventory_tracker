"""Daily job: email reminders for items due tomorrow.

Intended to be run once a day from cron. Example crontab line (08:00 daily):

    0 8 * * *  cd /home/pi/inventory_tracker && \
        /home/pi/inventory_tracker/.venv/bin/python reminder_job.py >> \
        /home/pi/inventory_tracker/data/reminder.log 2>&1

The job is idempotent within a day: each transaction is flagged
``reminder_sent = 1`` once its reminder goes out, so re-running won't double-mail.
The flag is only set after a *successful* send, so a transient Gmail outage
simply means the item is retried on the next run.

Exit code is non-zero if any reminder failed to send (handy for cron mail /
monitoring).
"""

from __future__ import annotations

import logging
import sys
from datetime import date, timedelta

import database as db
from email_service import EmailServiceError, GmailService

logger = logging.getLogger("reminder")


def run(target_due_date: date | None = None) -> int:
    """Send reminders for all open items due on ``target_due_date``.

    Defaults to *tomorrow*. Returns the number of reminders that FAILED to send
    (0 means everything went out cleanly).
    """
    due_on = target_due_date or (date.today() + timedelta(days=1))
    db.init_db()

    with db.get_connection() as conn:
        pending = db.get_open_transactions_due_on(conn, due_on)

    if not pending:
        logger.info("No items due on %s. Nothing to do.", due_on.isoformat())
        return 0

    logger.info("Found %d item(s) due on %s.", len(pending), due_on.isoformat())

    gmail = GmailService()
    try:
        gmail.authenticate()
    except EmailServiceError as exc:
        logger.error("Gmail not ready, aborting reminder run: %s", exc)
        return len(pending)

    failures = 0
    for tx in pending:
        try:
            gmail.send_due_reminder(tx)
        except EmailServiceError as exc:
            failures += 1
            logger.error(
                "Reminder failed for tx %s (%s -> %s): %s",
                tx.transaction_id,
                tx.item_name,
                tx.student_email,
                exc,
            )
            continue

        # Persist the flag in its own short transaction so one bad send can't
        # roll back already-recorded successes.
        with db.get_connection() as conn:
            db.mark_reminder_sent(conn, tx.transaction_id)
        logger.info(
            "Reminded %s about '%s' (due %s).",
            tx.student_email,
            tx.item_name,
            tx.due_date,
        )

    logger.info("Done. %d sent, %d failed.", len(pending) - failures, failures)
    return failures


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s"
    )
    failures = run()
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
