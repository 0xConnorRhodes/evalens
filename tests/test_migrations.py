"""The migration runner: upgrade paths, schema identity, refusal, backup, atomicity."""

import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from evalens import db
from evalens.db import migrate, seed

ALL = migrate.discover()
SEEDED = len(seed.parse_manufacturers(seed.MANUFACTURERS_SEED.read_bytes()))
HEAD = len(ALL)


def _schema(path: Path) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name"
        ).fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()
    finally:
        conn.close()
    return [version, *rows]


def _open(path: Path, migrations: tuple[db.Migration, ...] = ALL) -> sqlite3.Connection:
    """Open as code whose migration set is ``migrations`` would (seeds only at head)."""
    return db.open_database(path, notify=None, migrations=migrations, seed=migrations is ALL)


def _build_at(path: Path, version: int) -> None:
    """A database as code at ``version`` would have left it."""
    if version == 0:
        sqlite3.connect(path).close()
        return
    _open(path, ALL[:version]).close()


def _copy_migrations(tmp_path: Path) -> Path:
    target = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, target)
    return target


# ---------------------------------------------------------------- discovery


def test_packaged_migrations_are_contiguous_and_named() -> None:
    assert [m.version for m in ALL] == list(range(1, HEAD + 1))
    assert all(m.sql is not None for m in ALL)
    assert db.head_version() == HEAD


def test_discover_rejects_a_gap(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("")
    (tmp_path / "0003_c.sql").write_text("")
    with pytest.raises(db.MigrationError, match="gap"):
        migrate.discover(tmp_path)


def test_discover_rejects_two_names_for_one_version(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("")
    (tmp_path / "0001_b.py").write_text("")
    with pytest.raises(db.MigrationError, match="two names"):
        migrate.discover(tmp_path)


def test_discover_pairs_sql_and_python_and_ignores_other_files(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("")
    (tmp_path / "0001_a.py").write_text("")
    (tmp_path / "README.md").write_text("")
    (tmp_path / "__pycache__").mkdir()
    (only,) = migrate.discover(tmp_path)
    assert (only.name, only.sql, only.py) == ("a", tmp_path / "0001_a.sql", tmp_path / "0001_a.py")


# ---------------------------------------------------------------- upgrade paths


def test_fresh_database_is_at_head_with_history(tmp_path: Path) -> None:
    conn = _open(tmp_path / "evalens.db")
    try:
        assert db.schema_version(conn) == HEAD
        history = conn.execute("SELECT version, name, checksum FROM schema_migration").fetchall()
    finally:
        conn.close()
    assert [tuple(r) for r in history] == [(m.version, m.name, m.checksum) for m in ALL]


def test_fresh_database_makes_no_backup(tmp_path: Path) -> None:
    _open(tmp_path / "evalens.db").close()
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("version", range(HEAD))
def test_every_historical_version_upgrades_to_head(tmp_path: Path, version: int) -> None:
    path = tmp_path / "evalens.db"
    _build_at(path, version)
    lines: list[str] = []
    db.open_database(path, notify=lines.append).close()
    assert _schema(path)[0] == (HEAD,)
    if version == 0:
        assert lines == [f"evalens: created database {path} at schema v{HEAD}"]
    else:
        (backup,) = (tmp_path / "backups").glob(f"evalens-v{version}-*.db")
        assert lines == [
            f"evalens: migrated database {path} from schema v{version} to v{HEAD};"
            f" backup at {backup}"
        ]
        assert _schema(backup)[0] == (version,)


def test_fresh_and_stepwise_migrated_schemas_are_identical(tmp_path: Path) -> None:
    fresh, stepped = tmp_path / "fresh.db", tmp_path / "stepped.db"
    _open(fresh).close()
    for version in range(1, HEAD + 1):
        _open(stepped, ALL[:version]).close()
    assert _schema(fresh) == _schema(stepped)


def test_head_template_matches_a_fresh_build(head_db_template: Path, tmp_path: Path) -> None:
    _open(tmp_path / "fresh.db").close()
    assert _schema(head_db_template) == _schema(tmp_path / "fresh.db")


def test_v0_database_with_content_is_backed_up(tmp_path: Path) -> None:
    path = tmp_path / "evalens.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE scratch (x INTEGER)")
    conn.commit()
    conn.close()
    _open(path).close()
    assert list((tmp_path / "backups").glob("evalens-v0-*.db"))


def test_data_survives_migration_and_backup_holds_old_state(tmp_path: Path) -> None:
    path = tmp_path / "evalens.db"
    # Build at head-6: migration 0010 adds camera.latest, 0011 (M4) rebuilds
    # research_run, 0012 (M5) adds verkada_sync, 0013 adds run telemetry,
    # 0014 adds answer-product records, 0015 widens the verification check;
    # backup must hold pre-0010 state.
    conn = _open(path, ALL[:-6])
    conn.execute("INSERT INTO manufacturer (name, kind) VALUES ('Acme', 'third_party')")
    conn.execute("INSERT INTO camera (manufacturer_id, model, model_key) VALUES (1, 'M1', 'm1')")
    conn.close()

    conn = _open(path)
    try:
        row = conn.execute("SELECT model, latest FROM camera").fetchone()
    finally:
        conn.close()
    assert tuple(row) == ("M1", None)
    (backup,) = (tmp_path / "backups").glob("*.db")
    old = sqlite3.connect(backup)
    try:
        cols = {r[1] for r in old.execute("PRAGMA table_info(camera)")}
        assert old.execute("SELECT model FROM camera").fetchone() == ("M1",)
    finally:
        old.close()
    assert "latest" not in cols


def test_backup_dir_is_configurable(tmp_path: Path) -> None:
    path = tmp_path / "evalens.db"
    _build_at(path, 1)
    db.open_database(path, notify=None, backup_dir=tmp_path / "elsewhere").close()
    assert list((tmp_path / "elsewhere").glob("evalens-v1-*.db"))


def test_migration_is_announced_on_stderr_by_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db.open_database(tmp_path / "evalens.db").close()
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert f"at schema v{HEAD}" in err


def test_opening_head_database_is_quiet(db_path: Path) -> None:
    lines: list[str] = []
    db.open_database(db_path, notify=lines.append).close()
    assert lines == []


# ---------------------------------------------------------------- refusal


def test_database_newer_than_code_is_refused(db_path: Path) -> None:
    raw = sqlite3.connect(db_path)
    raw.execute(f"PRAGMA user_version = {HEAD + 1}")
    raw.close()
    before = _schema(db_path)
    with pytest.raises(db.DatabaseTooNewError) as info:
        db.open_database(db_path, notify=None)
    message = str(info.value)
    assert f"schema v{HEAD + 1}" in message
    assert f"(v{HEAD})" in message
    assert "uv tool upgrade evalens" in message
    assert _schema(db_path) == before
    assert not (db_path.parent / "backups").exists()


def test_head_database_refused_by_older_code(db_path: Path) -> None:
    with pytest.raises(db.DatabaseTooNewError, match=f"v{HEAD}, newer"):
        _open(db_path, ALL[:-1])


# ---------------------------------------------------------------- atomicity and the escape hatch


def test_failed_migration_rolls_back_everything(tmp_path: Path) -> None:
    migrations_dir = _copy_migrations(tmp_path)
    (migrations_dir / f"{HEAD + 1:04d}_broken.sql").write_text(
        "CREATE TABLE half_done (x INTEGER) STRICT;\nTHIS IS NOT SQL;\n"
    )
    path = tmp_path / "evalens.db"
    _build_at(path, HEAD)
    with pytest.raises(sqlite3.OperationalError):
        _open(path, migrate.discover(migrations_dir))
    schema = _schema(path)
    assert schema[0] == (HEAD,)
    assert not any(row[1] == "half_done" for row in schema[1:])
    assert list((tmp_path / "backups").glob(f"evalens-v{HEAD}-*.db"))


def test_foreign_key_violation_aborts_migration(tmp_path: Path) -> None:
    migrations_dir = _copy_migrations(tmp_path)
    (migrations_dir / f"{HEAD + 1:04d}_orphan.sql").write_text(
        "INSERT INTO camera (manufacturer_id, model, model_key) VALUES (999, 'X', 'x');"
    )
    path = tmp_path / "evalens.db"
    _build_at(path, HEAD)
    with pytest.raises(db.MigrationError, match="foreign key"):
        _open(path, migrate.discover(migrations_dir))
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT count(*) FROM camera").fetchone() == (0,)
        assert conn.execute("PRAGMA user_version").fetchone() == (HEAD,)
    finally:
        conn.close()


def test_python_data_migration_runs_after_its_sql(tmp_path: Path) -> None:
    migrations_dir = _copy_migrations(tmp_path)
    stem = f"{HEAD + 1:04d}_add_cube"
    (migrations_dir / f"{stem}.sql").write_text("CREATE TABLE note_tmp (x TEXT) STRICT;")
    (migrations_dir / f"{stem}.py").write_text(
        "def migrate(conn):\n"
        "    conn.execute(\"INSERT INTO note_tmp VALUES ('ran')\")\n"
        "    conn.execute(\"INSERT INTO form_factor (name) VALUES ('cube')\")\n"
    )
    path = tmp_path / "evalens.db"
    conn = _open(path, migrate.discover(migrations_dir))
    try:
        assert db.schema_version(conn) == HEAD + 1
        assert conn.execute("SELECT x FROM note_tmp").fetchone()[0] == "ran"
        assert conn.execute("SELECT 1 FROM form_factor WHERE name = 'cube'").fetchone()
        last = conn.execute("SELECT name FROM schema_migration ORDER BY version DESC").fetchone()
    finally:
        conn.close()
    assert last[0] == "add_cube"


def test_python_migration_without_migrate_function_fails(tmp_path: Path) -> None:
    migrations_dir = _copy_migrations(tmp_path)
    (migrations_dir / f"{HEAD + 1:04d}_empty.py").write_text("X = 1\n")
    path = tmp_path / "evalens.db"
    _build_at(path, HEAD)
    with pytest.raises(db.MigrationError, match="migrate"):
        _open(path, migrate.discover(migrations_dir))
    assert _schema(path)[0] == (HEAD,)


# ---------------------------------------------------------------- concurrency


@pytest.mark.parametrize("start", [0, 1])
def test_concurrent_openers_migrate_once(tmp_path: Path, start: int) -> None:
    path = tmp_path / "evalens.db"
    _build_at(path, start)
    barrier = threading.Barrier(4)
    errors: list[BaseException] = []
    lines: list[str] = []

    def worker() -> None:
        try:
            barrier.wait()
            db.open_database(path, notify=lines.append).close()
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(lines) == 1
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("SELECT count(*) FROM schema_migration").fetchone() == (HEAD,)
        assert conn.execute("SELECT count(*) FROM manufacturer").fetchone() == (SEEDED,)
    finally:
        conn.close()


def test_two_processes_migrating_at_once(tmp_path: Path) -> None:
    path = tmp_path / "evalens.db"
    _build_at(path, 1)
    go = tmp_path / "go"
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from evalens import db\n"
        "go = Path(sys.argv[2])\n"
        "while not go.exists(): time.sleep(0.005)\n"
        "db.open_database(Path(sys.argv[1])).close()\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(path), str(go)],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    go.touch()
    results = [(p.wait(timeout=30), p.stderr.read() if p.stderr else "") for p in procs]
    for p in procs:
        if p.stderr:
            p.stderr.close()
    assert [code for code, _ in results] == [0, 0]
    assert sum("migrated database" in err for _, err in results) == 1
    assert _schema(path)[0] == (HEAD,)
