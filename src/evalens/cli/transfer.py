"""`evalens import` (spreadsheets or a bundle) and `evalens export`."""

from pathlib import Path
from typing import Annotated

import typer

from evalens.cli._core import (
    as_dict,
    connect,
    dump_json,
    err,
    handle_errors,
    out,
    settings,
    usage,
)
from evalens.cli.camera import MfrOpt, WhereOpt
from evalens.cli.spec_select import confirm, resolve_spec
from evalens.services import bundle, cameras, importer


def _summary(r: importer.ImportResult) -> None:
    prefix = "[dry run] would " if r.dry_run else ""
    existing = len(r.cameras) - len(r.added)
    out(
        f"{prefix}{'add' if r.dry_run else 'added'} {len(r.added)} camera(s);"
        f" {existing} already known; {len(r.flagged)} flagged for research"
        f" ({r.requests_added} field request(s)); {r.rows} row(s) read"
    )
    if r.manufacturers_created:
        out(f"new manufacturer(s): {', '.join(r.manufacturers_created)}")
    for c in r.added:
        out(
            f"  + {c.manufacturer} {c.model}" + (f"  [{', '.join(c.flagged)}]" if c.flagged else "")
        )
    for c in r.cameras:
        if not c.added and c.flagged:
            out(f"  ~ {c.manufacturer} {c.model}  [{', '.join(c.flagged)}]")
    for n in r.near_matches:
        out(
            f"skipped {Path(n.file).name} row {n.row}: manufacturer {n.value!r} looks like a typo"
            f' of {n.suggestion!r} (fix: evalens manufacturer alias "{n.suggestion}" "{n.value}",'
            f" or correct the sheet)"
        )
    for n in r.unmatched:
        out(f"skipped {Path(n.file).name} row {n.row}: no model in {n.value!r}")
    if r.generic_skipped:
        names = sorted({n.value for n in r.generic_skipped})
        out(f"skipped {len(r.generic_skipped)} generic row(s): {', '.join(names)}")
    if r.blank_rows:
        out(f"skipped {r.blank_rows} row(s) with no manufacturer or model")


def _bundle_summary(r: bundle.BundleResult) -> None:
    prefix = "[dry run] would " if r.dry_run else ""
    out(
        f"{prefix}{'add' if r.dry_run else 'added'} {len(r.cameras_added)} camera(s),"
        f" {len(r.manufacturers_created)} manufacturer(s), {r.datasheets_added} datasheet(s),"
        f" {r.changes_imported} history row(s); filled {r.fields_filled} field(s);"
        f" {r.requests_added} research request(s)"
    )
    for c in r.conflicts:
        out(
            f"kept local {c.manufacturer} {c.model} {c.field}: {c.local!r}"
            f" (bundle has {c.bundle!r})"
        )
    for w in r.warnings:
        err(f"evalens: warning: {w}")


@handle_errors
def import_cmd(
    files: Annotated[
        list[Path] | None, typer.Argument(metavar="FILE...", help="Spreadsheets (.xlsx, .csv).")
    ] = None,
    bundle_file: Annotated[
        Path | None, typer.Option("--bundle", metavar="FILE", help="Load an export bundle.")
    ] = None,
    spec: Annotated[
        list[str] | None,
        typer.Option(
            "--spec",
            metavar="a,b|all",
            help="Fields to flag for research. Required: omit on a terminal for the fzf menu.",
        ),
    ] = None,
    no_research: Annotated[
        bool, typer.Option("--no-research", help="Add cameras without flagging them.")
    ] = False,
    dry_run: Annotated[bool, typer.Option("-n", "--dry-run", help="Change nothing.")] = False,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    mfr_column: Annotated[
        str | None,
        typer.Option("--manufacturer-column", metavar="NAME|N", help="import.manufacturer_column"),
    ] = None,
    model_column: Annotated[
        str | None, typer.Option("--model-column", metavar="NAME|N", help="import.model_column")
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Ingest spreadsheets (or a bundle with --bundle). Re-importing changes nothing."""
    if bundle_file is not None:
        if files:
            usage("give spreadsheets or --bundle FILE, not both")
        if spec or no_research or mfr_column or model_column:
            usage("--spec, --no-research, and column flags apply to spreadsheets, not --bundle")
        if not bundle_file.is_file():
            usage(f"no such file: {bundle_file}")
        with bundle_file.open(encoding="utf-8") as fh:
            lines = fh.readlines()
        bundle.parse(lines, bundle_file.name)  # a malformed bundle is a usage error, before work
        with connect(settings()) as conn:
            loaded = bundle.load(conn, lines, name=bundle_file.name, dry_run=dry_run)
        if as_json:
            out(dump_json({**dump_dict(loaded), "changed": loaded.changed}))
        else:
            _bundle_summary(loaded)
        return
    if not files:
        usage("no input files", fix="evalens import FILE... (or evalens import --bundle FILE)")
    for f in files:
        if not f.is_file():
            usage(f"no such file: {f}")
    s = settings(
        {
            "import.manufacturer_column": mfr_column,
            "import.model_column": model_column,
        }
    )
    chosen = (
        []
        if no_research
        else resolve_spec(
            spec, defaults=s.str_list("research.spec"), as_json=as_json, command="import"
        )
    )
    req = importer.ImportRequest(
        files=files,
        spec=chosen,
        research=not no_research,
        dry_run=dry_run,
        manufacturer_column=str(s["import.manufacturer_column"]) or None,
        model_column=str(s["import.model_column"]) or None,
    )
    prepared = importer.prepare(req)  # usage errors surface before the database is touched
    if not dry_run:
        confirm(
            [
                "Import will read: " + ", ".join(str(f) for f in files),
                "Cameras found will be added or updated"
                + (
                    f" and flagged for research on: {', '.join(chosen)}."
                    if chosen
                    else " without research flags."
                ),
            ],
            yes=yes,
            as_json=as_json,
        )
    with connect(s) as conn:
        result = importer.run(conn, prepared)
    if as_json:
        out(
            dump_json(
                {
                    **dump_dict(result),
                    "added": len(result.added),
                    "flagged": len(result.flagged),
                    "changed": result.changed,
                }
            )
        )
    else:
        _summary(result)
        if result.flagged and not result.dry_run:
            err("evalens: next: evalens research run --spec all")


def dump_dict(obj: object) -> dict[str, object]:
    return as_dict(obj)


@handle_errors
def export_cmd(
    file: Annotated[
        Path | None, typer.Argument(metavar="[FILE]", help="Write here (default: stdout).")
    ] = None,
    where: WhereOpt = None,
    manufacturer: MfrOpt = None,
) -> None:
    """NDJSON bundle of cameras, manufacturers, aliases, datasheet records, and history."""
    with connect(settings()) as conn:
        ids = (
            cameras.query_ids(
                conn, cameras.ListQuery(where=where or [], manufacturers=manufacturer or [])
            )
            if (where or manufacturer)
            else None
        )
        lines = list(bundle.export(conn, ids))
    text = "\n".join(lines) + "\n"
    if file is None:
        typer.echo(text, nl=False)
    else:
        tmp = file.with_name(file.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(file)
        err(f"evalens: wrote {len(lines) - 1} record(s) to {file}")
