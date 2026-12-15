import os
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from evalens import db

FIXTURES = Path(__file__).resolve().parent / "fixtures"
#: Tests never touch the network: the HCL page comes from a saved synthetic fixture.
HCL_FIXTURE = FIXTURES / "hcl_page.html"
HCL_URL = HCL_FIXTURE.as_uri()


def isolated_env(home: Path) -> dict[str, str]:
    """Environment for a child process whose config/data dirs live under ``home``."""
    home.mkdir(parents=True, exist_ok=True)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("EVALENS_", "ANTHROPIC_", "CLAUDE", "XDG_"))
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
        # Explicit on every platform: platformdirs ignores XDG on Windows.
        EVALENS_DATA_DIR=str(home / ".local" / "share" / "evalens"),
        EVALENS_HCL_URL=HCL_URL,
    )
    return env


@pytest.fixture
def isolated_home(tmp_path: Path) -> Iterator[dict[str, str]]:
    """Environment for a child process whose config/data dirs are an empty temp tree."""
    yield isolated_env(tmp_path / "home")


# ---------------------------------------------------------------- store fixtures


@pytest.fixture(scope="session")
def head_db_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A database built once per session by the real migrations and seeds."""
    path = tmp_path_factory.mktemp("template") / "evalens.db"
    db.open_database(path, notify=None).close()
    return path


@pytest.fixture
def db_path(head_db_template: Path, tmp_path: Path) -> Path:
    """A per-test copy of the head template (a file, not :memory:, for WAL)."""
    path = tmp_path / "data" / "evalens.db"
    path.parent.mkdir()
    shutil.copy(head_db_template, path)
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.open_database(db_path, notify=None)
    yield connection
    connection.close()


# ---------------------------------------------------------------- in-process CLI


class CliRun:
    """In-process ``evalens`` invocations against an isolated home and working directory."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from typer.testing import CliRunner

        self.root = root
        self.home = root / "home"
        self.cwd = root / "work"
        self.home.mkdir()
        self.cwd.mkdir()
        for key in list(os.environ):
            if key.startswith(("EVALENS_", "XDG_")):
                monkeypatch.delenv(key)
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("USERPROFILE", str(self.home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(self.home / ".config"))
        monkeypatch.setenv("XDG_DATA_HOME", str(self.home / ".local" / "share"))
        monkeypatch.setenv("NO_COLOR", "1")
        monkeypatch.setenv("COLUMNS", "200")
        monkeypatch.setenv("EVALENS_HCL_URL", HCL_URL)
        monkeypatch.chdir(self.cwd)
        # platformdirs ignores HOME/XDG on Windows (it asks the shell API), so pin
        # the two directories evalens uses to this test's tree on every platform.
        import platformdirs

        def _dir(kind: str):  # type: ignore[no-untyped-def]
            def resolve(appname: str | None = None, *a: object, **k: object) -> str:
                return str(self.home / kind / (appname or ""))

            return resolve

        monkeypatch.setattr(platformdirs, "user_config_dir", _dir("config"))
        monkeypatch.setattr(platformdirs, "user_data_dir", _dir("data"))
        self.runner = CliRunner()

    @property
    def data_dir(self) -> Path:
        from evalens.cli._core import default_data_dir

        return default_data_dir()

    @property
    def user_config(self) -> Path:
        from evalens.cli._core import user_config_path

        return user_config_path()

    def __call__(self, *argv: str, env: dict[str, str] | None = None):  # type: ignore[no-untyped-def]
        from evalens.cli import app

        return self.runner.invoke(app, list(argv), env=env, catch_exceptions=False)

    def json(self, *argv: str):  # type: ignore[no-untyped-def]
        import json

        result = self(*argv)
        assert result.exit_code == 0, result.stdout + result.stderr
        return json.loads(result.stdout)


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CliRun:
    return CliRun(tmp_path, monkeypatch)


def write_csv(path: Path, rows: list[list[str]]) -> Path:
    import csv

    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    return path


def write_xlsx(path: Path, rows: list[list[object]]) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def dump_tables(connection: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every user table's rows, for "nothing changed" assertions."""
    names = [
        r[0]
        for r in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    return {
        n: [tuple(r) for r in connection.execute(f"SELECT * FROM {n} ORDER BY 1")]  # noqa: S608
        for n in sorted(names)
    }
