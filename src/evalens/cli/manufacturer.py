"""`evalens manufacturer ...`."""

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
    require_yes,
    settings,
)
from evalens.services import manufacturers

app = typer.Typer(help="Manufacturers and their aliases.", no_args_is_help=True)


@app.command("list")
@handle_errors
def list_cmd(
    kind: Annotated[str | None, typer.Option("-k", "--kind", help="third_party|verkada")] = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List manufacturers with their aliases and camera counts."""
    with connect(settings()) as conn:
        rows = manufacturers.list_all(conn, kind)
    data = records(rows)
    emit_rows(
        data,
        ["id", "name", "kind", "cameras", "aliases"],
        pick_format(fmt, as_json),
        empty="no manufacturers",
    )


@app.command("add")
@handle_errors
def add_cmd(
    name: Annotated[str, typer.Argument(metavar="NAME")],
    kind: Annotated[str, typer.Option("--kind", help="third_party|verkada")] = "third_party",
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Add a manufacturer."""
    manufacturers.check_kind(kind)
    with connect(settings()) as conn:
        m = manufacturers.add(conn, name, kind)
    out(dump_json(m) if as_json else f"added {m.name} ({m.kind}, id {m.id})")


@app.command("alias")
@handle_errors
def alias_cmd(
    name: Annotated[str, typer.Argument(metavar="NAME", help="Existing manufacturer.")],
    alias: Annotated[
        str, typer.Argument(metavar="ALIAS", help="Spelling that should resolve to it.")
    ],
) -> None:
    """Make another spelling resolve to a manufacturer."""
    with connect(settings()) as conn:
        m = manufacturers.add_alias(conn, name, alias)
    out(f"{alias} -> {m.name}")


@app.command("merge")
@handle_errors
def merge_cmd(
    source: Annotated[str, typer.Argument(metavar="SOURCE", help="Manufacturer to fold away.")],
    target: Annotated[str, typer.Argument(metavar="TARGET", help="Manufacturer that remains.")],
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Fold SOURCE into TARGET: cameras and aliases move, SOURCE is deleted."""
    require_yes(yes, "manufacturer merge")
    with connect(settings()) as conn:
        r = manufacturers.merge(conn, source, target)
    if as_json:
        out(dump_json(r))
    else:
        out(
            f"merged {r.source} into {r.target}: {r.cameras_moved} camera(s),"
            f" {r.aliases_moved} alias(es) moved"
        )
