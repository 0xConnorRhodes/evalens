"""`camdb research ...`: queue bookkeeping and run status. `research run` arrives in M4."""

from typing import Annotated, Any

import typer

from camdb.cli._core import (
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
from camdb.cli.camera import IdOpt, MfrArg, MfrOpt, ModelArg, WhereOpt
from camdb.services import cameras, research

app = typer.Typer(help="The research queue and research runs.", no_args_is_help=True)

SpecOpt = Annotated[
    list[str] | None,
    typer.Option("--spec", metavar="a,b", help="Fields to research (default: research.spec)."),
]


def _targets(
    conn: Any,
    mfr: str | None,
    model: str | None,
    camera_id: int | None,
    where: list[str] | None,
    manufacturer: list[str] | None,
) -> list[int]:
    if mfr or model or camera_id is not None:
        return [cameras.resolve(conn, mfr, model, camera_id).id]
    return cameras.query_ids(
        conn, cameras.ListQuery(where=where or [], manufacturers=manufacturer or [])
    )


@app.command("queue")
@handle_errors
def queue_cmd(
    manufacturer: MfrOpt = None,
    fmt: Annotated[Fmt, typer.Option("--format")] = Fmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """What is flagged for research, in research order."""
    with connect(settings()) as conn:
        ids = (
            cameras.query_ids(conn, cameras.ListQuery(manufacturers=manufacturer))
            if manufacturer
            else None
        )
        entries = research.queue(conn, ids)
    rows = [
        {
            "id": e.camera_id,
            "manufacturer": e.manufacturer,
            "model": e.model,
            "status": e.status,
            "fields": e.fields,
            "notes": e.notes,
            "requested_at": e.requested_at,
        }
        for e in entries
    ]
    emit_rows(
        rows,
        ["id", "manufacturer", "model", "status", "fields", "notes", "requested_at"],
        pick_format(fmt, as_json),
        empty="research queue is empty",
    )


@app.command("request")
@handle_errors
def request_cmd(
    mfr: MfrArg = None,
    model: ModelArg = None,
    camera_id: IdOpt = None,
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
    spec: SpecOpt = None,
    note: Annotated[str | None, typer.Option("--note", help="Hint shown to the agent.")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Flag one camera (MFR MODEL) or a filtered set (-w/-m) for research."""
    one = bool(mfr or model or camera_id is not None)
    if one and (where or manufacturer):
        usage("give MFR MODEL (or --id) or -w/-m filters, not both")
    if not one and not (where or manufacturer):
        usage("nothing to flag", fix="give MFR MODEL, --id N, or -w EXPR / -m NAME")
    if one and camera_id is None and not (mfr and model):
        usage("missing MODEL", fix="camdb research request MFR MODEL")
    s = settings({"research.spec": split_csv(spec) or None})
    with connect(s) as conn:
        ids = _targets(conn, mfr, model, camera_id, where, manufacturer)
        result = research.request(conn, ids, s.str_list("research.spec"), note)
    if as_json:
        out(dump_json(result))
    else:
        out(f"flagged {result.cameras} camera(s); {result.added} new field request(s)")


@app.command("clear")
@handle_errors
def clear_cmd(
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Confirm.")] = False,
    dry_run: Annotated[
        bool, typer.Option("-n", "--dry-run", help="Show what would clear.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Drop research flags (all, or those matching -m/-w)."""
    if not dry_run:
        require_yes(yes, "research clear")
    with connect(settings()) as conn:
        ids = (
            cameras.query_ids(
                conn, cameras.ListQuery(where=where or [], manufacturers=manufacturer or [])
            )
            if (where or manufacturer)
            else None
        )
        result = research.clear(conn, ids, dry_run=dry_run)
    if as_json:
        out(dump_json(result))
    else:
        verb = "would clear" if dry_run else "cleared"
        out(f"{verb} {result.removed} request(s) on {result.cameras} camera(s)")


@app.command("status")
@handle_errors
def status_cmd(
    run: Annotated[
        int | None, typer.Argument(metavar="[RUN]", help="Run id (default: current or latest).")
    ] = None,
    fmt: Annotated[ObjFmt, typer.Option("--format")] = ObjFmt.table,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """A research run's state and per-camera progress."""
    with connect(settings()) as conn:
        r = research.get_run(conn, run)
    if pick_format(fmt, as_json) is ObjFmt.json:
        out(dump_json(r))
        return
    if r is None:
        err("camdb: no research runs yet")
        return
    out(
        f"run {r.id}: {r.status}"
        + (" (stop requested)" if r.cancel_requested and r.status == "running" else "")
        + f", started {r.started_at}"
        + (f", finished {r.finished_at}" if r.finished_at else "")
    )
    if r.error:
        out(f"error: {r.error}")
    if r.items:
        out(
            table_text(
                [
                    {
                        "manufacturer": i.manufacturer,
                        "model": i.model,
                        "state": i.state,
                        "activity": i.activity or i.message,
                        "turns": i.turns,
                        "cost_usd": i.cost_usd,
                    }
                    for i in r.items
                ],
                ["manufacturer", "model", "state", "activity", "turns", "cost_usd"],
            )
        )


@app.command("stop")
@handle_errors
def stop_cmd() -> None:
    """Ask the running research run to stop after its current camera."""
    with connect(settings()) as conn:
        r = research.stop(conn)
    if r.run_id is None:
        err("camdb: no research run is running")
    elif r.already_requested:
        out(f"run {r.run_id}: stop was already requested")
    else:
        out(f"run {r.run_id}: stop requested; it ends after the current camera")
