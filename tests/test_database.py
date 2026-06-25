"""Integration tests for the SQLite persistence layer."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

import config
import database as db


def _add_item(barcode: str = "0001", name: str = "Arduino Uno R3") -> None:
    with db.get_connection() as conn:
        db.upsert_inventory_item(conn, barcode, name, "demo")


def test_init_creates_tables(temp_db: Path) -> None:
    with db.get_connection() as conn:
        names = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {"inventory", "students", "transactions"} <= names


def test_checkout_sets_status_and_due_date(temp_db: Path) -> None:
    _add_item()
    today = date(2026, 6, 24)
    with db.get_connection() as conn:
        tx = db.create_checkout(
            conn,
            barcode="0001",
            student_email="jane.doe@marymount.edu.co",
            student_prefix="jane.doe",
            checkout_date=today,
        )
        item = db.get_inventory_item(conn, "0001")

    assert item is not None and item.status == "checked_out"
    assert tx.due_date == (today + timedelta(days=config.LOAN_PERIOD_DAYS)).isoformat()
    assert tx.checkout_date == today.isoformat()


def test_checkout_unknown_barcode_raises(temp_db: Path) -> None:
    with db.get_connection() as conn:
        with pytest.raises(LookupError):
            db.create_checkout(
                conn,
                barcode="nope",
                student_email="x@marymount.edu.co",
                student_prefix="x",
            )


def test_double_checkout_rejected(temp_db: Path) -> None:
    _add_item()
    with db.get_connection() as conn:
        db.create_checkout(
            conn, barcode="0001", student_email="a@m.co", student_prefix="a"
        )
    with db.get_connection() as conn:
        with pytest.raises(ValueError):
            db.create_checkout(
                conn, barcode="0001", student_email="b@m.co", student_prefix="b"
            )


def test_due_query_and_reminder_flag(temp_db: Path) -> None:
    _add_item()
    today = date(2026, 6, 24)
    due = today + timedelta(days=config.LOAN_PERIOD_DAYS)

    with db.get_connection() as conn:
        tx = db.create_checkout(
            conn,
            barcode="0001",
            student_email="jane@marymount.edu.co",
            student_prefix="jane",
            checkout_date=today,
        )

    # Found before reminder is sent.
    with db.get_connection() as conn:
        pending = db.get_open_transactions_due_on(conn, due)
    assert [t.transaction_id for t in pending] == [tx.transaction_id]

    # Once flagged, it's excluded (idempotency guard).
    with db.get_connection() as conn:
        db.mark_reminder_sent(conn, tx.transaction_id)
    with db.get_connection() as conn:
        assert db.get_open_transactions_due_on(conn, due) == []


def test_return_frees_item_and_excludes_from_due(temp_db: Path) -> None:
    _add_item()
    today = date(2026, 6, 24)
    due = today + timedelta(days=config.LOAN_PERIOD_DAYS)

    with db.get_connection() as conn:
        db.create_checkout(
            conn,
            barcode="0001",
            student_email="jane@marymount.edu.co",
            student_prefix="jane",
            checkout_date=today,
        )

    with db.get_connection() as conn:
        assert db.mark_returned(conn, "0001", returned=today) is True
        item = db.get_inventory_item(conn, "0001")
        assert item is not None and item.status == "available"
        assert db.get_open_transactions_due_on(conn, due) == []

    # Returning something with no open loan is a no-op.
    with db.get_connection() as conn:
        assert db.mark_returned(conn, "0001") is False


def test_returned_item_can_be_checked_out_again(temp_db: Path) -> None:
    _add_item()
    with db.get_connection() as conn:
        db.create_checkout(
            conn, barcode="0001", student_email="a@m.co", student_prefix="a"
        )
        db.mark_returned(conn, "0001")
        tx2 = db.create_checkout(
            conn, barcode="0001", student_email="b@m.co", student_prefix="b"
        )
    assert tx2.student_email == "b@m.co"
