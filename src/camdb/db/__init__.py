"""SQLite connection handling and migrations. The only package that imports sqlite3."""

import sqlite3
from pathlib import Path


def connect(path: Path) -> sqlite3.Connection:
    """Open the database file at ``path``. Placeholder until M1 adds migrations."""
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def sqlite_version() -> str:
    return sqlite3.sqlite_version
