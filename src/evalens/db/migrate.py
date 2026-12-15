"""The migration runner.

Migrations live in ``evalens/migrations/`` as ``NNNN_name.sql`` with an
optional ``NNNN_name.py`` (a data migration defining ``migrate(conn)``;
when both exist the SQL runs first). Versions are contiguous from 1,
forward-only, and immutable once released. ``PRAGMA user_version`` is the
authority; ``schema_migration`` is the readable history.
"""

import hashlib
import importlib.util
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from evalens.db.errors import DatabaseTooNewError, MigrationError

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"

_FILE = re.compile(r"^(\d{4})_([a-z0-9_]+)\.(sql|py)$")


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: Path | None
    py: Path | None

    @property
    def checksum(self) -> str:
        digest = hashlib.sha256()
        for part in (self.sql, self.py):
            if part is not None:
                digest.update(part.read_bytes())
        return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class MigrationReport:
    from_version: int
    to_version: int
    backup: Path | None


def discover(directory: Path = MIGRATIONS_DIR) -> tuple[Migration, ...]:
    """Read the migration set from ``directory``; reject gaps and name clashes."""
    names: dict[int, str] = {}
    files: dict[tuple[int, str], Path] = {}
    for path in sorted(directory.iterdir()):
        match = _FILE.match(path.name)
        if match is None:
            continue
        version, name, ext = int(match[1]), match[2], match[3]
        if names.setdefault(version, name) != name:
            raise MigrationError(
                f"migration {version:04d} has two names: {names[version]!r} and {name!r}"
            )
        files[version, ext] = path
    migrations = []
    for expected, version in enumerate(sorted(names), start=1):
        if version != expected:
            raise MigrationError(f"migration numbering has a gap: expected {expected:04d}")
        migrations.append(
            Migration(
                version, names[version], files.get((version, "sql")), files.get((version, "py"))
            )
        )
    return tuple(migrations)


def user_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def _is_empty(conn: sqlite3.Connection) -> bool:
    count: int = conn.execute("SELECT count(*) FROM sqlite_schema").fetchone()[0]
    return count == 0


def _backup(conn: sqlite3.Connection, backup_dir: Path, version: int) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"evalens-v{version}-{stamp}.db"
    n = 1
    while target.exists():
        target = backup_dir / f"evalens-v{version}-{stamp}-{n}.db"
        n += 1
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    return target


def _run_python(conn: sqlite3.Connection, migration: Migration, path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        f"evalens_migration_{migration.version:04d}", path
    )
    if spec is None or spec.loader is None:
        raise MigrationError(f"cannot load migration {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    func = getattr(module, "migrate", None)
    if not callable(func):
        raise MigrationError(f"migration {path} defines no migrate(conn) function")
    func(conn)


def migrate(
    conn: sqlite3.Connection,
    migrations: Sequence[Migration],
    *,
    path: Path,
    backup_dir: Path,
) -> MigrationReport | None:
    """Bring ``conn`` to the head of ``migrations``. Returns None when already there.

    ``conn`` must be in autocommit mode (no implicit transactions).
    """
    head = len(migrations)
    current = user_version(conn)
    if current > head:
        raise DatabaseTooNewError(path, current, head)
    if current == head:
        return None

    # A brand-new file has nothing worth keeping; anything else is backed up.
    backup = None if current == 0 and _is_empty(conn) else _backup(conn, backup_dir, current)

    # foreign_keys cannot change inside a transaction; the SQLite-recommended
    # procedure is off, migrate, foreign_key_check, commit, on.
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Another process may have migrated while we waited for the lock.
            start = user_version(conn)
            if start > head:
                raise DatabaseTooNewError(path, start, head)
            for migration in migrations[start:]:
                if migration.sql is not None:
                    conn.executescript(migration.sql.read_text(encoding="utf-8"))
                if migration.py is not None:
                    _run_python(conn, migration, migration.py)
                conn.execute(
                    "INSERT INTO schema_migration (version, name, checksum) VALUES (?, ?, ?)",
                    (migration.version, migration.name, migration.checksum),
                )
                conn.execute(f"PRAGMA user_version = {migration.version:d}")
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise MigrationError(
                    f"migration to v{head} left {len(violations)} foreign key violation(s), "
                    f"first: {tuple(violations[0])}"
                )
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")

    if start == head:
        return None
    return MigrationReport(from_version=start, to_version=head, backup=backup)
