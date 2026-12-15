"""`evalens db path | backup | check`."""

from pathlib import Path
from typing import Annotated

import typer

from evalens.cli._core import (
    Fmt,
    connect,
    emit_rows,
    handle_errors,
    out,
    pick_format,
    records,
    settings,
)
from evalens.services import maintenance, store

app = typer.Typer(help="The database file: path, backup, check.", no_args_is_help=True)


@app.command("path")
@handle_errors
def path_cmd() -> None:
    """Print the database file path."""
    out(str(store.db_path(settings().path("data_dir"))))


@app.command("backup")
@handle_errors
def backup_cmd(
    target: Annotated[
        Path | None, typer.Argument(metavar="[PATH]", help="Backup file (default: backups/).")
    ] = None,
) -> None:
    """Copy the live database (SQLite online backup) and print the backup path."""
    s = settings()
    with connect(s) as conn:
        path = maintenance.backup(conn, s.path("data_dir") / "backups", target)
    out(str(path))


@app.command("check")
@handle_errors
def check_cmd(
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Integrity, foreign keys, and cached datasheet files. Exit 1 on a failure."""
    s = settings()
    with connect(s) as conn:
        report = maintenance.check(conn, s.path("datasheets_dir"))
    emit_rows(
        records(report.findings),
        ["check", "level", "detail"],
        pick_format(fmt, as_json),
    )
    if not report.ok:
        raise typer.Exit(1)
