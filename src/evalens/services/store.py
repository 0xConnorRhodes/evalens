"""Opening the store. Paths are resolved at the edge and passed in."""

from collections.abc import Callable
from pathlib import Path

from evalens import db

DB_FILENAME = "evalens.db"
#: The database file's name before the Evalens rename.
LEGACY_DB_FILENAME = "camdb.db"


def db_path(data_dir: Path) -> Path:
    return data_dir / DB_FILENAME


def _migrate_legacy_db_file(path: Path) -> None:
    """Rename a legacy-named database file beside ``path`` into place, once.

    Covers a data directory that already holds the database under its
    pre-rename name (an explicitly passed data dir, or one whose
    directory-level migration did not run). The -wal/-shm sidecars move
    with it. Any failure leaves the legacy file untouched.
    """
    if path.exists():
        return
    legacy = path.with_name(LEGACY_DB_FILENAME)
    if not legacy.is_file():
        return
    try:
        legacy.rename(path)
        for suffix in ("-wal", "-shm"):
            sidecar = path.with_name(LEGACY_DB_FILENAME + suffix)
            if sidecar.exists():
                sidecar.rename(path.with_name(path.name + suffix))
    except OSError:
        pass


def open_store(path: Path, notify: Callable[[str], None] | None = None) -> db.Connection:
    """Open the database at ``path`` (created, migrated, and seeded as needed).

    ``notify`` receives the one-line migration notice; the front end routes it
    to stderr.
    """
    _migrate_legacy_db_file(path)
    return db.open_database(path, notify=notify)
