"""SQLite persistence layer for the inventory kiosk.

Run this module directly to (idempotently) create the schema and seed a couple
of demo rows:

    python database.py            # create schema
    python database.py --seed     # create schema + insert demo inventory

The schema has three tables:

* ``inventory``     – every physical item, keyed by its printed barcode.
* ``students``      – one row per student email seen by the kiosk.
* ``transactions``  – an append-only ledger of checkouts / returns.

Everything else in the project imports the helper functions defined here rather
than issuing raw SQL, so the storage details stay in one place.
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterator, Optional

import config

logger = logging.getLogger(__name__)

DATE_FMT = "%Y-%m-%d"


# --------------------------------------------------------------------------- #
# Typed row containers
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class InventoryItem:
    barcode: str
    name: str
    description: str
    status: str  # "available" | "checked_out"


@dataclass(frozen=True, slots=True)
class DueTransaction:
    """A checked-out item, joined with the student who holds it."""

    transaction_id: int
    barcode: str
    item_name: str
    student_email: str
    checkout_date: str
    due_date: str


# --------------------------------------------------------------------------- #
# Connection handling
# --------------------------------------------------------------------------- #
@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection, committing on success.

    Foreign keys are enabled per-connection (SQLite disables them by default),
    and ``Row`` is used so callers can access columns by name.
    """
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #
_SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory (
    barcode      TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'available'
                 CHECK (status IN ('available', 'checked_out')),
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS students (
    email        TEXT PRIMARY KEY,
    prefix       TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS transactions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode        TEXT NOT NULL REFERENCES inventory(barcode),
    student_email  TEXT NOT NULL REFERENCES students(email),
    checkout_date  TEXT NOT NULL,   -- ISO date (YYYY-MM-DD)
    due_date       TEXT NOT NULL,   -- ISO date (YYYY-MM-DD)
    returned_date  TEXT,            -- NULL while still on loan
    reminder_sent  INTEGER NOT NULL DEFAULT 0,  -- 0/1 guard against dup reminders
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Speeds up the nightly "due tomorrow" sweep.
CREATE INDEX IF NOT EXISTS idx_tx_open_due
    ON transactions (due_date) WHERE returned_date IS NULL;
"""


def init_db() -> None:
    """Create all tables and indexes if they do not already exist."""
    with get_connection() as conn:
        conn.executescript(_SCHEMA)
    logger.info("Database initialised at %s", config.DB_PATH)


# --------------------------------------------------------------------------- #
# Inventory helpers
# --------------------------------------------------------------------------- #
def get_inventory_item(conn: sqlite3.Connection, barcode: str) -> Optional[InventoryItem]:
    row = conn.execute(
        "SELECT barcode, name, description, status FROM inventory WHERE barcode = ?",
        (barcode,),
    ).fetchone()
    if row is None:
        return None
    return InventoryItem(
        barcode=row["barcode"],
        name=row["name"],
        description=row["description"],
        status=row["status"],
    )


def upsert_inventory_item(
    conn: sqlite3.Connection, barcode: str, name: str, description: str = ""
) -> None:
    """Insert an item, or update its name/description if the barcode exists."""
    conn.execute(
        """
        INSERT INTO inventory (barcode, name, description)
        VALUES (?, ?, ?)
        ON CONFLICT(barcode) DO UPDATE SET
            name = excluded.name,
            description = excluded.description
        """,
        (barcode, name, description),
    )


def set_item_status(conn: sqlite3.Connection, barcode: str, status: str) -> None:
    if status not in ("available", "checked_out"):
        raise ValueError(f"Invalid status: {status!r}")
    conn.execute("UPDATE inventory SET status = ? WHERE barcode = ?", (status, barcode))


# --------------------------------------------------------------------------- #
# Student helpers
# --------------------------------------------------------------------------- #
def upsert_student(conn: sqlite3.Connection, email: str, prefix: str) -> None:
    """Record a student. No-op (other than touching) if they already exist."""
    conn.execute(
        """
        INSERT INTO students (email, prefix) VALUES (?, ?)
        ON CONFLICT(email) DO NOTHING
        """,
        (email, prefix),
    )


# --------------------------------------------------------------------------- #
# Transaction helpers
# --------------------------------------------------------------------------- #
def create_checkout(
    conn: sqlite3.Connection,
    *,
    barcode: str,
    student_email: str,
    student_prefix: str,
    checkout_date: Optional[date] = None,
    loan_days: int = config.LOAN_PERIOD_DAYS,
) -> DueTransaction:
    """Record a checkout end-to-end.

    Ensures the student exists, writes the ledger row, flips the item to
    ``checked_out``, and returns a fully-populated :class:`DueTransaction`
    (the email service consumes this).

    Raises
    ------
    LookupError
        If the barcode is not present in the inventory table.
    ValueError
        If the item is already checked out.
    """
    item = get_inventory_item(conn, barcode)
    if item is None:
        raise LookupError(f"Unknown barcode: {barcode!r}")
    if item.status == "checked_out":
        raise ValueError(f"Item {barcode!r} ({item.name}) is already checked out.")

    checkout = checkout_date or date.today()
    due = checkout + timedelta(days=loan_days)

    upsert_student(conn, student_email, student_prefix)
    cursor = conn.execute(
        """
        INSERT INTO transactions (barcode, student_email, checkout_date, due_date)
        VALUES (?, ?, ?, ?)
        """,
        (barcode, student_email, checkout.strftime(DATE_FMT), due.strftime(DATE_FMT)),
    )
    set_item_status(conn, barcode, "checked_out")

    return DueTransaction(
        transaction_id=int(cursor.lastrowid),
        barcode=barcode,
        item_name=item.name,
        student_email=student_email,
        checkout_date=checkout.strftime(DATE_FMT),
        due_date=due.strftime(DATE_FMT),
    )


def get_open_transactions_due_on(
    conn: sqlite3.Connection, due_on: date
) -> list[DueTransaction]:
    """Return all not-yet-returned items whose due date equals ``due_on``."""
    rows = conn.execute(
        """
        SELECT t.id, t.barcode, i.name AS item_name, t.student_email,
               t.checkout_date, t.due_date
        FROM transactions AS t
        JOIN inventory AS i ON i.barcode = t.barcode
        WHERE t.returned_date IS NULL
          AND t.reminder_sent = 0
          AND t.due_date = ?
        ORDER BY t.student_email
        """,
        (due_on.strftime(DATE_FMT),),
    ).fetchall()
    return [
        DueTransaction(
            transaction_id=row["id"],
            barcode=row["barcode"],
            item_name=row["item_name"],
            student_email=row["student_email"],
            checkout_date=row["checkout_date"],
            due_date=row["due_date"],
        )
        for row in rows
    ]


def mark_reminder_sent(conn: sqlite3.Connection, transaction_id: int) -> None:
    conn.execute(
        "UPDATE transactions SET reminder_sent = 1 WHERE id = ?", (transaction_id,)
    )


def mark_returned(
    conn: sqlite3.Connection, barcode: str, returned: Optional[date] = None
) -> bool:
    """Close the most recent open loan for ``barcode`` and free the item.

    Returns ``True`` if an open loan was found and closed.
    """
    returned = returned or date.today()
    row = conn.execute(
        """
        SELECT id FROM transactions
        WHERE barcode = ? AND returned_date IS NULL
        ORDER BY id DESC LIMIT 1
        """,
        (barcode,),
    ).fetchone()
    if row is None:
        return False
    conn.execute(
        "UPDATE transactions SET returned_date = ? WHERE id = ?",
        (returned.strftime(DATE_FMT), row["id"]),
    )
    set_item_status(conn, barcode, "available")
    return True


# --------------------------------------------------------------------------- #
# CLI entry point
# --------------------------------------------------------------------------- #
def _seed_demo_data() -> None:
    demo = [
        ("0001", "Arduino Uno R3", "Microcontroller dev board"),
        ("0002", "Soldering Iron #4", "Hakko 60W, station 4"),
        ("0003", "Digital Caliper", "Mitutoyo 150mm"),
    ]
    with get_connection() as conn:
        for barcode, name, desc in demo:
            upsert_inventory_item(conn, barcode, name, desc)
    logger.info("Seeded %d demo inventory rows.", len(demo))


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialise the kiosk database.")
    parser.add_argument(
        "--seed", action="store_true", help="Insert demo inventory rows after init."
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    init_db()
    if args.seed:
        _seed_demo_data()
    print(f"Database ready at {config.DB_PATH}")


if __name__ == "__main__":
    main()
