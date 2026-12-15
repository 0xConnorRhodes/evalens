"""SQLite connection handling, migrations, and seeds. The only package that imports sqlite3.

The service layer opens a database with :func:`open_database` and gets back
a migrated, seeded connection. It refers to the connection type and SQLite's
error classes through the aliases here, never through ``sqlite3`` itself.
"""

import sqlite3
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from evalens.db import migrate as _migrate
from evalens.db import seed as _seed
from evalens.db.errors import DatabaseTooNewError, MigrationError, StoreError
from evalens.db.keys import manufacturer_key, model_key
from evalens.db.migrate import Migration, MigrationReport

__all__ = [
    "Connection",
    "DatabaseTooNewError",
    "IntegrityError",
    "Migration",
    "MigrationError",
    "MigrationReport",
    "Row",
    "StoreError",
    "backup",
    "foreign_key_check",
    "head_version",
    "integrity_check",
    "manufacturer_key",
    "model_key",
    "open_database",
    "schema_version",
    "sqlite_version",
    "transaction",
]

Connection = sqlite3.Connection
Row = sqlite3.Row
IntegrityError = sqlite3.IntegrityError

BUSY_TIMEOUT_MS = 5000


def _stderr(line: str) -> None:
    sys.stderr.write(line + "\n")


def sqlite_version() -> str:
    return sqlite3.sqlite_version


def head_version() -> int:
    """The schema version this code migrates to."""
    return len(_migrate.discover())


def schema_version(conn: Connection) -> int:
    return _migrate.user_version(conn)


def _configure(conn: Connection) -> None:
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS:d}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    _ensure_wal(conn)


def _ensure_wal(conn: Connection) -> None:
    """Switch to WAL (persistent once set).

    Changing the journal mode while another connection holds a lock returns
    SQLITE_BUSY without consulting the busy handler, so a first open racing
    another first open retries here, within the same busy budget.
    """
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as exc:
            busy = exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
            if not busy or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def open_database(
    path: Path,
    *,
    backup_dir: Path | None = None,
    notify: Callable[[str], None] | None = _stderr,
    migrations: Sequence[Migration] | None = None,
    seed: bool = True,
) -> Connection:
    """Open (creating if needed) the database at ``path``, migrated and seeded.

    Pending migrations run automatically after a backup to
    ``backup_dir`` (default: ``backups/`` next to the database file), and
    one line describing the migration is passed to ``notify`` (stderr by
    default; automatic, not silent). A database newer than this code raises
    :class:`DatabaseTooNewError`. ``migrations`` overrides the packaged
    migration set and ``seed=False`` skips seed loading (tests use both to
    stand in for older code).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, autocommit=True, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        conn.row_factory = sqlite3.Row
        _configure(conn)
        migration_set = _migrate.discover() if migrations is None else migrations
        report = _migrate.migrate(
            conn,
            migration_set,
            path=path,
            backup_dir=backup_dir if backup_dir is not None else path.parent / "backups",
        )
        if report is not None and notify is not None:
            if report.backup is None:
                notify(f"evalens: created database {path} at schema v{report.to_version}")
            else:
                notify(
                    f"evalens: migrated database {path} from schema v{report.from_version} "
                    f"to v{report.to_version}; backup at {report.backup}"
                )
        if seed:
            _seed.load_manufacturers(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def transaction(conn: Connection) -> Iterator[Connection]:
    """A write transaction (``BEGIN IMMEDIATE``). Never hold one across a network or model call."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def backup(conn: Connection, target: Path) -> Path:
    """Copy the live database to ``target`` with SQLite's online backup API."""
    target.parent.mkdir(parents=True, exist_ok=True)
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return target


def integrity_check(conn: Connection) -> list[str]:
    """``PRAGMA integrity_check`` problems; empty when the file is sound."""
    rows = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
    return [] if rows == ["ok"] else rows


def foreign_key_check(conn: Connection) -> list[tuple[object, ...]]:
    """``PRAGMA foreign_key_check`` violations as (table, rowid, parent, fk index)."""
    return [tuple(r) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
