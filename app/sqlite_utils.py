"""Shared SQLite connection helper with WAL mode and lock timeout."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


def connect_sqlite(
    db_path: Path,
    *,
    timeout: float = 5.0,
    row_factory: Any = None,
) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode, NORMAL sync, and busy_timeout=5000ms."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=timeout)
    if row_factory is not None:
        conn.row_factory = row_factory
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn
