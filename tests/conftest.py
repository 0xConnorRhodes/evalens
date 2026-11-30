import os
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from camdb import db


@pytest.fixture
def isolated_home(tmp_path: Path) -> Iterator[dict[str, str]]:
    """Environment for a child process whose config/data dirs are an empty temp tree."""
    home = tmp_path / "home"
    home.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CAMDB_", "ANTHROPIC_", "CLAUDE", "XDG_"))
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_DATA_HOME=str(home / ".local" / "share"),
        XDG_STATE_HOME=str(home / ".local" / "state"),
        XDG_CACHE_HOME=str(home / ".cache"),
        NO_COLOR="1",
        COLUMNS="120",
    )
    yield env


# ---------------------------------------------------------------- store fixtures


@pytest.fixture(scope="session")
def head_db_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A database built once per session by the real migrations and seeds."""
    path = tmp_path_factory.mktemp("template") / "camdb.db"
    db.open_database(path, notify=None).close()
    return path


@pytest.fixture
def db_path(head_db_template: Path, tmp_path: Path) -> Path:
    """A per-test copy of the head template (a file, not :memory:, for WAL)."""
    path = tmp_path / "data" / "camdb.db"
    path.parent.mkdir()
    shutil.copy(head_db_template, path)
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.open_database(db_path, notify=None)
    yield connection
    connection.close()
