"""Shared pytest fixtures.

The DB fixture redirects ``config.DB_PATH`` / ``config.DATA_DIR`` at a per-test
temp directory, so tests never touch the real ``data/inventory.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

import config
import database as db


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    db_path = tmp_path / "test_inventory.db"
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    db.init_db()
    yield db_path
