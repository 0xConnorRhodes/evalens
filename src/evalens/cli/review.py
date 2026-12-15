"""`evalens review`: bare, the web review queue; or list | show | approve."""

from typing import Annotated

import typer

from evalens.cli._core import (
    Fmt,
    connect,
    dump_json,
    emit_rows,
    handle_errors,
    out,
    pick_format,
    records,
    settings,
)
from evalens.cli.camera import CHANGE_COLUMNS, IdOpt, MfrArg, ModelArg, SetOpt, address, change_row
from evalens.cli.serve import launch_ui
from evalens.services import cameras, review

app = typer.Typer(help="Review pending changes: list, show, approve.")


@app.callback(invoke_without_command=True)
def _main(
    ctx: typer.Context,
    port: Annotated[int, typer.Option("--port", help="Port (default 8765).")] = 8765,
    host: Annotated[str, typer.Option("--host", help="Bind address.")] = "127.0.0.1",
    open_: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """Bare `evalens review` opens the web UI on the review queue."""
    if ctx.invoked_subcommand is None:
        launch_ui("/review", port=port, host=host, open_=open_)


@app.command("list")
@handle_errors
def list_cmd(
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Cameras with changes pending review."""
    with connect(settings()) as conn:
        rows = review.pending(conn)
    emit_rows(
        records(rows),
        ["camera_id", "manufacturer", "model", "status", "pending", "oldest_change"],
        pick_format(fmt, as_json),
        empty="nothing pending review",
    )


@app.command("show")
@handle_errors
def show_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """One camera's pending changes, oldest to newest, with their evidence."""
    address(mfr, model, camera_id)
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        changes = review.changes(conn, ref.id)
    fmt = pick_format(fmt, as_json)
    if fmt is Fmt.json:
        out(dump_json({"camera": ref, "changes": changes}))
        return
    rows = [
        {
            **change_row(c),
            "page": c.source_page,
            "quote": c.source_quote,
            "verified": c.quote_verified,
        }
        for c in changes
    ]
    emit_rows(
        rows,
        [*CHANGE_COLUMNS[:-1], "page", "quote", "verified"],
        fmt,
        empty=f"{ref.manufacturer} {ref.model}: nothing pending review",
    )


@app.command("approve")
@handle_errors
def approve_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    set_: SetOpt = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Approve one camera's pending changes; --set edits apply first as human changes."""
    address(mfr, model, camera_id)
    edits = cameras.parse_assignments(set_ or [])
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        result = review.approve(conn, ref.id, edits)
    if as_json:
        out(dump_json(result))
    else:
        out(
            f"approved {result.manufacturer} {result.model}: {result.approved} change(s),"
            f" {len(result.edits)} edit(s); status {result.status}"
        )
