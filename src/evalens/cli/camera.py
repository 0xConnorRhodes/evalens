"""`evalens camera ...` and `evalens list`."""

from pathlib import Path
from typing import Annotated

import typer

from evalens.cli._core import (
    Fmt,
    ObjFmt,
    connect,
    dump_json,
    emit_rows,
    err,
    handle_errors,
    out,
    pick_format,
    require_yes,
    settings,
    split_csv,
    table_text,
    usage,
)
from evalens.services import cameras, importer
from evalens.services import fields as registry

app = typer.Typer(help="One camera: list, show, add, set, history, undo, rm.", no_args_is_help=True)

MfrArg = Annotated[str | None, typer.Argument(metavar="MFR", help="Manufacturer (alias-resolved).")]
ModelArg = Annotated[str | None, typer.Argument(metavar="MODEL", help="Model.")]
IdOpt = Annotated[int | None, typer.Option("--id", help="Camera id (instead of MFR MODEL).")]
JsonOpt = Annotated[bool, typer.Option("--json", help="Shorthand for --format json.")]
SetOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--set", metavar="FIELD=VALUE", help="Set a field (repeatable); empty value clears."
    ),
]
WhereOpt = Annotated[
    list[str] | None,
    typer.Option("-w", "--where", metavar="EXPR", help="Filter term (repeatable, ANDed)."),
]
MfrOpt = Annotated[
    list[str] | None,
    typer.Option("-m", "--manufacturer", metavar="NAME", help="Manufacturer (repeatable or a,b)."),
]
KindOpt = Annotated[
    str | None,
    typer.Option("-k", "--kind", metavar="third_party|verkada", help="Manufacturer kind."),
]

IDENTITY_COLUMNS = ["id", "manufacturer", "model", "kind", "status"]
DEFAULT_COLUMNS = [
    "id",
    "manufacturer",
    "model",
    "status",
    "resolution_mp",
    "form_factor",
    "environment",
    "onvif_status",
]


def address(mfr: str | None, model: str | None, camera_id: int | None) -> None:
    """Usage checks before any work: MFR MODEL or --id."""
    if camera_id is not None and (mfr or model):
        usage("give either MFR MODEL or --id, not both")
    if camera_id is None and not (mfr and model):
        usage("missing camera: give MFR MODEL or --id N", fix="evalens camera list")


def print_camera(cam: cameras.Camera) -> None:
    rows: list[dict[str, object]] = [
        {"field": "id", "value": cam.id},
        {"field": "manufacturer", "value": cam.manufacturer},
        {"field": "model", "value": cam.model},
        {"field": "kind", "value": cam.kind},
        {"field": "status", "value": cam.status},
    ]
    rows += [{"field": k, "value": cameras.value_for_display(k, v)} for k, v in cam.fields.items()]
    rows += [
        {"field": "aliases", "value": ", ".join(cam.aliases)},
        {"field": "research", "value": ", ".join(cam.research_fields)},
        {"field": "pending_changes", "value": cam.pending_changes},
        {"field": "updated_at", "value": cam.updated_at},
    ]
    out(table_text(rows, ["field", "value"]))


def change_row(c: cameras.Change) -> dict[str, object]:
    return {
        "change": c.id,
        "field": c.field,
        "old": cameras.value_for_display(c.field, c.old),
        "new": cameras.value_for_display(c.field, c.new),
        "actor": c.actor,
        "changed_at": c.changed_at,
        "reviewed": "yes" if c.reviewed_at else "pending",
    }


CHANGE_COLUMNS = ["change", "field", "old", "new", "actor", "changed_at", "reviewed"]


@app.command("list")
@handle_errors
def list_cmd(
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
    kind: KindOpt = None,
    status: Annotated[
        list[str] | None, typer.Option("--status", help="new|research|review|audited (repeatable).")
    ] = None,
    input_files: Annotated[
        list[Path] | None,
        typer.Option("--input", metavar="FILE", help="Only cameras named in this spreadsheet."),
    ] = None,
    columns: Annotated[
        str | None, typer.Option("--columns", help="Comma-separated columns to show.")
    ] = None,
    fmt: Annotated[Fmt, typer.Option("--format", help="Output format.")] = Fmt.table,
    as_json: JsonOpt = False,
    output: Annotated[Path | None, typer.Option("-o", "--output", help="Write to a file.")] = None,
) -> None:
    """Filter and list cameras."""
    fmt = pick_format(fmt, as_json)
    cols = split_csv([columns]) if columns else None
    if cols:
        bad = [c for c in cols if c not in IDENTITY_COLUMNS and c not in registry.FIELDS]
        if bad:
            usage(
                f"unknown column {bad[0]!r}",
                fix="columns: " + ", ".join(IDENTITY_COLUMNS + list(registry.FIELDS)),
            )
    s = settings()
    with connect(s) as conn:
        ids = None
        if input_files:
            ids = importer.models_in(
                conn,
                input_files,
                str(s["import.manufacturer_column"]) or None,
                str(s["import.model_column"]) or None,
            )
        rows = cameras.list_cameras(
            conn,
            cameras.ListQuery(
                where=where or [],
                manufacturers=manufacturer or [],
                kind=kind,
                statuses=split_csv(status),
                camera_ids=ids,
            ),
        )
    flat = [
        {
            "id": r.id,
            "manufacturer": r.manufacturer,
            "model": r.model,
            "kind": r.kind,
            "status": r.status,
            **r.fields,
        }
        for r in rows
    ]
    if cols is None:
        cols = IDENTITY_COLUMNS + list(registry.FIELDS) if fmt is not Fmt.table else DEFAULT_COLUMNS
    emit_rows(flat, cols, fmt, output, empty="no cameras match")


@app.command("show")
@handle_errors
def show_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    fmt: Annotated[ObjFmt, typer.Option("--format")] = ObjFmt.table,
    as_json: JsonOpt = False,
) -> None:
    """Show one camera."""
    address(mfr, model, camera_id)
    with connect(settings()) as conn:
        cam = cameras.show(conn, cameras.resolve(conn, mfr, model, camera_id).id)
    if pick_format(fmt, as_json) is ObjFmt.json:
        out(dump_json(cam))
    else:
        print_camera(cam)


@app.command("add")
@handle_errors
def add_cmd(
    mfr: Annotated[str, typer.Argument(metavar="MFR")],
    model: Annotated[str, typer.Argument(metavar="MODEL")],
    set_: SetOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Add a camera (its kind comes from the manufacturer)."""
    values = cameras.parse_assignments(set_ or [])
    with connect(settings()) as conn:
        cam = cameras.add(conn, mfr, model, values, actor="human")
    if as_json:
        out(dump_json(cam))
    else:
        err(f"evalens: added {cam.manufacturer} {cam.model} (id {cam.id})")
        print_camera(cam)


@app.command("set")
@handle_errors
def set_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    set_: SetOpt = None,
    camera_id: IdOpt = None,
    as_json: JsonOpt = False,
) -> None:
    """Set fields on one camera as human edits."""
    address(mfr, model, camera_id)
    if not set_:
        usage("nothing to set", fix="add --set FIELD=VALUE (repeatable)")
    values = cameras.parse_assignments(set_)
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        changes = cameras.set_fields(conn, ref.id, values, actor="human")
    if as_json:
        out(dump_json(changes))
    elif not changes:
        err(f"evalens: {ref.manufacturer} {ref.model}: no changes (values already set)")
    else:
        out(table_text([change_row(c) for c in changes], CHANGE_COLUMNS))


@app.command("history")
@handle_errors
def history_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    field: Annotated[str | None, typer.Option("--field", help="Only this field.")] = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: JsonOpt = False,
) -> None:
    """Every recorded change to one camera, oldest first."""
    address(mfr, model, camera_id)
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        changes = cameras.history(conn, ref.id, field)
    fmt = pick_format(fmt, as_json)
    if fmt is Fmt.json:
        out(dump_json(changes))
    else:
        emit_rows(
            [change_row(c) for c in changes], CHANGE_COLUMNS, fmt, empty="no changes recorded"
        )


@app.command("undo")
@handle_errors
def undo_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    change: Annotated[
        int | None, typer.Option("--change", help="Change id to undo (default: the latest).")
    ] = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    as_json: JsonOpt = False,
) -> None:
    """Revert one change by applying its old value (logged as a new human change)."""
    address(mfr, model, camera_id)
    require_yes(yes, "camera undo")
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        result = cameras.undo(conn, ref.id, change)
    if as_json:
        out(dump_json(result))
    else:
        out(table_text([change_row(result.applied)], CHANGE_COLUMNS))
        err(f"evalens: undid change {result.undone.id} on {ref.manufacturer} {ref.model}")


@app.command("rm")
@handle_errors
def rm_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    as_json: JsonOpt = False,
) -> None:
    """Delete a camera and its history."""
    address(mfr, model, camera_id)
    require_yes(yes, "camera rm")
    with connect(settings()) as conn:
        ref = cameras.resolve(conn, mfr, model, camera_id)
        cameras.remove(conn, ref.id)
    if as_json:
        out(dump_json(ref))
    else:
        out(f"removed {ref.manufacturer} {ref.model} (id {ref.id})")
