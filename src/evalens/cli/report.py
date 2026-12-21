"""`evalens report bom | compatibility | ccq | equivalents INPUT`: one pipeline, one flag set.

Each report imports its input implicitly (unknown models are added and
flagged for research), syncs the HCL first when it has never synced or is
stale (warning and proceeding when that fails), writes an Assumptions sheet,
and prints the output path as its only stdout line.
"""

from pathlib import Path
from typing import Annotated

import typer

from evalens import platform
from evalens.cli._core import connect, err, handle_errors, out, settings, split_csv, usage
from evalens.cli.spec_select import confirm, resolve_spec
from evalens.services import hcl, reports

app = typer.Typer(
    help="Reports over an inventory spreadsheet: bom, compatibility, ccq, equivalents.",
    no_args_is_help=True,
)

InputArg = Annotated[
    Path, typer.Argument(metavar="INPUT", help="Inventory spreadsheet (.xlsx or .csv).")
]
OutputOpt = Annotated[
    Path | None,
    typer.Option("-o", "--output", metavar="PATH", help="Default: <input-stem>.<report>.xlsx."),
]
OpenOpt = Annotated[
    bool | None,
    typer.Option("--open/--no-open", help="Open the workbook when done (report.open)."),
]
CountOpt = Annotated[
    str | None,
    typer.Option(
        "--count-column",
        metavar="NAME|N",
        help="Quantity column; without it each row is one camera (report.count_column).",
    ),
]
StrictOpt = Annotated[
    bool, typer.Option("--strict", help="Exit 3 when any input row is unmatched.")
]
SpecOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--spec",
        metavar="a,b|all",
        help="Fields to flag for research. Required: omit on a terminal for the fzf menu.",
    ),
]
MfrColOpt = Annotated[
    str | None,
    typer.Option("--manufacturer-column", metavar="NAME|N", help="import.manufacturer_column"),
]
ModelColOpt = Annotated[
    str | None, typer.Option("--model-column", metavar="NAME|N", help="import.model_column")
]
MsrpOpt = Annotated[
    bool | None,
    typer.Option("--msrp/--no-msrp", help="Show the Verkada MSRP column (report.msrp)."),
]

# Settings recorded on every Assumptions sheet, in order.
_ASSUMED = (
    "report.count_column",
    "report.encoder_mp",
    "report.missing_mp",
    "report.replace",
    "report.msrp",
    "report.encoder_equivalent",
    "report.exclude_form_factors",
    "research.spec",
    "import.manufacturer_column",
    "import.model_column",
    "hcl.max_age_days",
)


def _show(value: object) -> str:
    if value is None or value == "" or value == []:
        return "(unset)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _run(
    kind: reports.Kind,
    input_file: Path,
    output: Path | None,
    open_: bool | None,
    count_column: str | None,
    strict: bool,
    spec: list[str] | None,
    mfr_column: str | None,
    model_column: str | None,
    flags: dict[str, object] | None = None,
    yes: bool = False,
) -> None:
    if not input_file.is_file():
        usage(f"no such file: {input_file}", fix="evalens report KIND INPUT")
    s = settings(
        {
            "report.open": open_,
            "report.count_column": count_column,
            "import.manufacturer_column": mfr_column,
            "import.model_column": model_column,
            **(flags or {}),
        }
    )
    chosen = resolve_spec(
        spec, defaults=s.str_list("research.spec"), as_json=False, command=f"report {kind}"
    )
    confirm(
        [
            f"Write the {kind} report for {input_file}.",
            f"New cameras found will be added and flagged for research on: {', '.join(chosen)}.",
        ],
        yes=yes,
        as_json=False,
    )
    assumptions = [
        reports.Assumption(
            k,
            ", ".join(chosen) if k == "research.spec" else _show(s[k]),
            "flag" if k == "research.spec" else s.values[k].source,
        )
        for k in _ASSUMED
    ]
    req = reports.ReportRequest(
        kind=kind,
        input=input_file,
        output=(output or reports.default_output(input_file, kind)).resolve(),
        spec=chosen,
        manufacturer_column=str(s["import.manufacturer_column"]) or None,
        model_column=str(s["import.model_column"]) or None,
        count_column=str(s["report.count_column"]) or None,
        encoder_mp=s.optional_float("report.encoder_mp"),
        missing_mp=s.optional_float("report.missing_mp"),
        replace=s.str_list("report.replace") if kind == "bom" else [],
        msrp=bool(s["report.msrp"]),
        encoder_equivalent=str(s["report.encoder_equivalent"]) or None,
        exclude_form_factors=s.str_list("report.exclude_form_factors"),
        assumptions=assumptions,
    )
    prepared = reports.prepare(req)  # usage errors before the database is touched
    max_age = int(str(s["hcl.max_age_days"]))
    with connect(s) as conn:
        reports.resolve_replace(conn, req)  # an unknown --replace name stops before any import
        fresh = hcl.ensure_fresh(conn, str(s["hcl.url"]), max_age)
        if fresh.synced is not None:
            err(f"evalens: synced HCL ({fresh.synced.entries} entries)")
        if fresh.warning:
            err(f"evalens: warning: {fresh.warning}")
        result = reports.run(conn, prepared, fresh.describe())
    imp = result.import_result
    if imp is not None:
        if imp.added:
            err(f"evalens: added {len(imp.added)} new camera(s) to the database")
        if imp.manufacturers_created:
            err(f"evalens: new manufacturer(s): {', '.join(imp.manufacturers_created)}")
        for n in imp.near_matches:
            err(
                f"evalens: warning: row {n.row}: manufacturer {n.value!r} looks like a typo of"
                f' {n.suggestion!r} (fix: evalens manufacturer alias "{n.suggestion}" "{n.value}")'
            )
        for n in imp.unmatched:
            err(f"evalens: warning: row {n.row}: no model in {n.value!r}")
        if imp.generic_skipped:
            names = sorted({n.value for n in imp.generic_skipped})
            err(f"evalens: skipped {len(imp.generic_skipped)} generic row(s): {', '.join(names)}")
    for w in result.warnings:
        err(f"evalens: warning: {w}")
    if result.follow_up:
        err(f"evalens: {result.unresearched} model(s) are unresearched; next: {result.follow_up}")
    out(str(result.output))
    if s["report.open"]:
        platform.open_path(result.output)
    if strict and result.unmatched_rows:
        raise typer.Exit(3)


@app.command("bom")
@handle_errors
def bom_cmd(
    input_file: InputArg,
    output: OutputOpt = None,
    encoder_mp: Annotated[
        float | None,
        typer.Option("--encoder-mp", metavar="MP", help="Megapixels for every encoder channel."),
    ] = None,
    missing_mp: Annotated[
        float | None,
        typer.Option(
            "--missing-mp", metavar="MP", help="Include rows with no model at this resolution."
        ),
    ] = None,
    replace: Annotated[
        list[str] | None,
        typer.Option(
            "--replace",
            metavar="MFR,...|all",
            help="Replace these manufacturers' cameras with Verkada equivalents.",
        ),
    ] = None,
    msrp: MsrpOpt = None,
    count_column: CountOpt = None,
    strict: StrictOpt = False,
    open_: OpenOpt = None,
    spec: SpecOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    mfr_column: MfrColOpt = None,
    model_column: ModelColOpt = None,
) -> None:
    """Bill of materials: Command Connector cameras, streams, and connector sizing."""
    _run(
        "bom",
        input_file,
        output,
        open_,
        count_column,
        strict,
        spec,
        mfr_column,
        model_column,
        {
            "report.encoder_mp": encoder_mp,
            "report.missing_mp": missing_mp,
            "report.replace": split_csv(replace) or None,
            "report.msrp": msrp,
        },
        yes=yes,
    )


@app.command("compatibility")
@handle_errors
def compatibility_cmd(
    input_file: InputArg,
    output: OutputOpt = None,
    count_column: CountOpt = None,
    strict: StrictOpt = False,
    open_: OpenOpt = None,
    spec: SpecOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    mfr_column: MfrColOpt = None,
    model_column: ModelColOpt = None,
) -> None:
    """Each model on the Verkada compatibility ladder, with a summary."""
    _run(
        "compatibility",
        input_file,
        output,
        open_,
        count_column,
        strict,
        spec,
        mfr_column,
        model_column,
        yes=yes,
    )


@app.command("ccq")
@handle_errors
def ccq_cmd(
    input_file: InputArg,
    output: OutputOpt = None,
    count_column: CountOpt = None,
    strict: StrictOpt = False,
    open_: OpenOpt = None,
    spec: SpecOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    mfr_column: MfrColOpt = None,
    model_column: ModelColOpt = None,
) -> None:
    """The CCQ form's inventory section, laid out to paste into the form."""
    _run(
        "ccq",
        input_file,
        output,
        open_,
        count_column,
        strict,
        spec,
        mfr_column,
        model_column,
        yes=yes,
    )


@app.command("equivalents")
@handle_errors
def equivalents_cmd(
    input_file: InputArg,
    output: OutputOpt = None,
    msrp: MsrpOpt = None,
    count_column: CountOpt = None,
    strict: StrictOpt = False,
    open_: OpenOpt = None,
    spec: SpecOpt = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Skip the confirmation.")] = False,
    mfr_column: MfrColOpt = None,
    model_column: ModelColOpt = None,
) -> None:
    """Each third-party model with its closest current Verkada camera (and its MSRP)."""
    _run(
        "equivalents",
        input_file,
        output,
        open_,
        count_column,
        strict,
        spec,
        mfr_column,
        model_column,
        {"report.msrp": msrp},
        yes=yes,
    )
