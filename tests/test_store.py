"""Database file location and the legacy (pre-rename) file migration."""

from pathlib import Path

from evalens import db, platform
from evalens.services import manufacturers, store


def test_db_path_uses_evalens_filename(tmp_path: Path) -> None:
    assert store.db_path(tmp_path) == tmp_path / "evalens.db"


def test_migrate_legacy_dir_moves_when_new_missing(tmp_path: Path) -> None:
    legacy = tmp_path / "old-home" / "camdb"
    legacy.mkdir(parents=True)
    (legacy / "config.toml").write_text("x = 1\n")
    new = tmp_path / "new-home" / "evalens"
    assert platform.migrate_legacy_dir(new, legacy) == new
    assert (new / "config.toml").read_text() == "x = 1\n"
    assert not legacy.exists()


def test_migrate_legacy_dir_noop_when_new_exists(tmp_path: Path) -> None:
    legacy = tmp_path / "camdb"
    legacy.mkdir()
    new = tmp_path / "evalens"
    new.mkdir()
    assert platform.migrate_legacy_dir(new, legacy) == new
    assert legacy.exists() and new.exists()


def test_migrate_legacy_dir_noop_without_legacy(tmp_path: Path) -> None:
    new = tmp_path / "evalens"
    assert platform.migrate_legacy_dir(new, tmp_path / "camdb") == new
    assert not new.exists()


def _seeded_legacy_db(path: Path) -> None:
    conn = db.open_database(path, notify=None)
    manufacturers.add(conn, "Zenith Cam")
    conn.close()


def test_open_store_migrates_legacy_db_file(tmp_path: Path) -> None:
    legacy = tmp_path / store.LEGACY_DB_FILENAME
    _seeded_legacy_db(legacy)
    opened = store.open_store(store.db_path(tmp_path))
    try:
        assert (tmp_path / "evalens.db").is_file()
        assert not legacy.exists()
        names = [row[0] for row in opened.execute("SELECT name FROM manufacturer")]
        assert "Zenith Cam" in names  # alongside the seeded manufacturers
    finally:
        opened.close()


def test_open_store_prefers_existing_evalens_db(tmp_path: Path) -> None:
    conn = db.open_database(tmp_path / "evalens.db", notify=None)
    conn.close()
    legacy = tmp_path / store.LEGACY_DB_FILENAME
    legacy.write_bytes(b"not a database")
    opened = store.open_store(store.db_path(tmp_path))
    opened.close()
    assert legacy.read_bytes() == b"not a database"  # untouched: new file exists
