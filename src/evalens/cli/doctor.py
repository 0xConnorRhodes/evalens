"""`evalens doctor`: troubleshooting only; no command requires it."""

import shutil
from typing import Annotated

import typer

from evalens.cli._core import (
    Fmt,
    emit_rows,
    handle_errors,
    local_config_path,
    pick_format,
    records,
    settings,
    user_config_path,
)
from evalens.services import maintenance, store, system


@handle_errors
def doctor_cmd(
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """SQLite version, paths, database state, Claude CLI presence, datasheet cache."""
    s = settings()
    data_dir = s.path("data_dir")
    path = store.db_path(data_dir)
    local = local_config_path()
    inputs = maintenance.DoctorInputs(
        sqlite_version=system.version_info().sqlite,
        data_dir=data_dir,
        db_path=path,
        datasheets_dir=s.path("datasheets_dir"),
        user_config=user_config_path(),
        local_config=local if local.is_file() else None,
        claude_cli=shutil.which("claude"),
    )
    try:
        conn = store.open_store(path)
    except Exception as exc:  # doctor reports; it does not stop at the first problem
        report = maintenance.doctor(None, inputs)
        report.add("database_error", "fail", f"{type(exc).__name__}: {exc}")
    else:
        try:
            report = maintenance.doctor(conn, inputs)
        finally:
            conn.close()
    emit_rows(
        records(report.findings),
        ["check", "level", "detail"],
        pick_format(fmt, as_json),
    )
    if not report.ok:
        raise typer.Exit(1)
