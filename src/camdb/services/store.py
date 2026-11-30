"""Opening the store. Paths are resolved at the edge and passed in."""

from collections.abc import Callable
from pathlib import Path

from camdb import db

DB_FILENAME = "camdb.db"


def db_path(data_dir: Path) -> Path:
    return data_dir / DB_FILENAME


def open_store(path: Path, notify: Callable[[str], None] | None = None) -> db.Connection:
    """Open the database at ``path`` (created, migrated, and seeded as needed).

    ``notify`` receives the one-line migration notice; the front end routes it
    to stderr.
    """
    return db.open_database(path, notify=notify)
