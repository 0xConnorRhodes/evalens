"""Dev-only parity check (docs/acceptance.md, M3): old tool vs camdb on the same inputs.

1. Convert the old CouchDB data to a bundle (couch_to_bundle.py, under the
   old tool's interpreter) and load it into a fresh camdb data dir with
   ``camdb import --bundle``; sync the HCL.
2. Build input spreadsheets from the converted cameras (model names only)
   plus a few hand-written edge rows (no model, a misspelled manufacturer,
   an unknown one, a generic "model" both tools skip, an alternate spelling
   that is only an alias).
3. Run every old report and the matching camdb report on the same inputs.
4. Diff row data, classification, and the CCQ layout, and sort every
   difference into a named category (CATS below). Anything the rules cannot
   explain is reported as UNEXPLAINED and fails the run.

Everything is written under --work (outside the repo). Nothing here is
committed output: the old data includes customer notes. docs/parity.md is
written from this tool's output.

    uv run python tools/parity/run_parity.py --old-repo ~/code/camdb --work /tmp/parity
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from couch_to_bundle import FORM_FACTORS  # noqa: E402

OLD_KEYS = {
    "panasonic",
    "axis",
    "hanwha",
    "sony",
    "vivotek",
    "bosch",
    "advidia",
    "2n",
    "aiphone",
    "arecont",
    "avigilon",
    "triton",
    "hikvision",
    "interlogix",
}  # manufacturers the old tool's name table recognizes

# Why a row or cell differs. Every difference carries exactly one of these;
# docs/parity.md lists them with counts and the reason each is intended.
SIBLING = (
    "old reported the model under a sibling (its lookup takes the first stored model"
    " that starts with the input)"
)
ROW_PER_INPUT = (
    "old wrote one row per input row, so two inputs that met one camera stay two"
    " rows; new sums them"
)
ALIAS = "new resolved an alternate spelling to its camera and summed the counts"
MFR_UNKNOWN = "manufacturer the old tool did not recognize (misspelled or unknown)"
FF_LABEL = "form factor label: old free text, new lookup value"
FF_LOOKUP = "form factor with no lookup value (converter leaves it unknown)"
HCL_DATA = "HCL: old document carries no flag, the live mirror lists the model"
UNRESEARCHED = "row marked unresearched (required by cli.md)"
LENS_FIELD = "lens type shown from the varifocal field"
LENS_NARROW = "equivalent narrowed to a varifocal Verkada camera"
FF_NORM = "equivalent found after the old free-text form factor was normalized"
UNEXPLAINED = "UNEXPLAINED"
CATS = (
    SIBLING,
    ROW_PER_INPUT,
    ALIAS,
    MFR_UNKNOWN,
    FF_LABEL,
    FF_LOOKUP,
    HCL_DATA,
    UNRESEARCHED,
    LENS_FIELD,
    LENS_NARROW,
    FF_NORM,
    UNEXPLAINED,
)

Key = tuple[str, str]  # (manufacturer casefolded, model as written)
Rows = list[tuple[Key, list[object]]]


def sh(
    argv: list[str], cwd: Path, env: dict[str, str], answers: bool = False
) -> subprocess.CompletedProcess[str]:
    # The old tool prompts (unmatched manufacturers in bom, encoder model in
    # rip-and-replace). Answer "y" to proceed with matched cameras only; its
    # repo config already supplies the encoder model, so no other input is read.
    # The new tool runs with stdin closed, as the no-prompt rule requires.
    proc = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        input="y\n" * 20 if answers else None,
        stdin=None if answers else subprocess.DEVNULL,
        check=False,
        timeout=600,
    )
    if proc.returncode != 0:
        sys.stderr.write(f"$ {' '.join(argv)}\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}\n")
        raise SystemExit(f"command failed ({proc.returncode})")
    return proc


def write_xlsx(path: Path, rows: list[list[object]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def rows_of(path: Path, sheet: str | None = None) -> list[list[object]]:
    wb = openpyxl.load_workbook(path)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def blank(v: object) -> object:
    return "" if v is None else v


def same(a: object, b: object) -> bool:
    if isinstance(a, int | float) and isinstance(b, int | float):
        return float(a) == float(b)
    return a == b


def keyed(rows: list[list[object]], cols: tuple[int, ...]) -> Rows:
    """``(key, cells)`` per data row, in sheet order; ``cols`` picks the cells compared."""
    out: Rows = []
    for r in rows[1:]:
        cells = [blank(r[c]) if c < len(r) else "" for c in cols]
        if not any(cells[:2]):
            continue
        # Keys are casefolded on both parts: the old tool writes manufacturer
        # names in its own lowercase form, and the Context lookups (aliases,
        # varifocal, siblings) are all keyed casefolded. The cells keep the
        # sheet's original text for the cell-by-cell diff.
        out.append(((str(cells[0]).casefold(), str(cells[1]).casefold()), cells))
    return out


def first(rows: Rows) -> dict[Key, list[object]]:
    """Key -> cells, keeping the first row for a key the sheet repeats."""
    out: dict[Key, list[object]] = {}
    for k, cells in rows:
        out.setdefault(k, cells)
    return out


def header_of(rows: list[list[object]]) -> list[str]:
    """Column headers of the main table (side summary blocks start with these labels)."""
    side = ("Total models", "CC Bom", "Verkada Model")
    return [str(c) for c in rows[0] if c is not None and str(c) not in side]


# ------------------------------------------------------------------ the diff


class Context:
    """What the rules need to know about the converted data and the inputs."""

    def __init__(self, bundle: Path, unrecognized: set[Key]) -> None:
        self.cameras: dict[Key, dict] = {}  # (mfr casefold, model casefold) -> record
        self.alias_of: dict[Key, str] = {}  # alternate spelling -> camera model
        self.unrecognized = unrecognized
        for line in bundle.read_text().splitlines():
            rec = json.loads(line)
            if rec.get("type") != "camera":
                continue
            k = (rec["manufacturer"].casefold(), rec["model"].casefold())
            self.cameras[k] = rec
            for a in rec.get("aliases", []):
                self.alias_of[(rec["manufacturer"].casefold(), a.casefold())] = rec["model"]

    def varifocal(self, k: Key) -> bool:
        return self.cameras.get(k, {}).get("fields", {}).get("varifocal") is True


def _sibling(k: Key, old: dict[Key, list[object]]) -> Key | None:
    """The old row that reported model ``k`` under a longer model starting with it."""
    mfr, model = k
    return next(
        (om for om in old if om[0] == mfr and om[1].lower().startswith(model) and om[1] != model),
        None,
    )


def compare(
    name: str, old_rows: Rows, new_rows: Rows, columns: list[str], ctx: Context
) -> dict[str, object]:
    """Diff two sheets' data rows; every difference gets a category."""
    old, new = first(old_rows), first(new_rows)
    diffs: list[dict[str, object]] = []
    cats: Counter[str] = Counter()
    pos = {c: i for i, c in enumerate(columns)}

    def note(cat: str, **item: object) -> None:
        cats[cat] += 1
        diffs.append({"category": cat, **item})

    # Rows only one tool has, and what they do to the counts of common rows:
    # the new tool merges alternate spellings into their camera; the old tool
    # folded a sibling input into the row it reported that input under.
    merged: dict[Key, list[list[object]]] = {}
    folded: dict[Key, list[list[object]]] = {}
    for k in sorted(old.keys() - new.keys()):
        if k[0] == "":
            note(MFR_UNKNOWN, row=list(k), only="old", old=old[k])
            continue
        target = ctx.alias_of.get(k)
        tk = (k[0], target.casefold()) if target else None
        if tk is not None and tk in new:
            merged.setdefault(tk, []).append(old[k])
            note(ALIAS, row=list(k), only="old", old=old[k], resolves_to=target)
        else:
            note(UNEXPLAINED, row=list(k), only="old", old=old[k])
    for k in sorted(new.keys() - old.keys()):
        om = _sibling(k, old)
        if om is not None:
            folded.setdefault(om, []).append(new[k])
            note(SIBLING, row=list(k), only="new", new=new[k], old_row=list(om))
        elif k in ctx.unrecognized:
            note(MFR_UNKNOWN, row=list(k), only="new", new=new[k])
        else:
            note(UNEXPLAINED, row=list(k), only="new", new=new[k])

    def expected(k: Key, i: int) -> float:
        cell = lambda r: float(r[i])  # noqa: E731
        return (
            sum(cell(r) for kk, r in old_rows if kk == k)
            + sum(cell(r) for r in merged.get(k, []))
            - sum(cell(r) for r in folded.get(k, []))
        )

    for k in sorted(old.keys() & new.keys()):
        o, n = old[k], new[k]
        ff_i = pos.get("Form Factor")
        old_ff = str(o[ff_i]).strip().lower() if ff_i is not None else ""
        for i, col in enumerate(columns):
            if i < 2 or same(o[i], n[i]):
                continue
            a, b = o[i], n[i]
            cat = UNEXPLAINED
            if col in ("Count", "Total Streams"):
                if float(b) == expected(k, i):
                    cat = (
                        ROW_PER_INPUT
                        if sum(1 for kk, _ in old_rows if kk == k) > 1 or k in folded
                        else ALIAS
                    )
            elif col == "Form Factor":
                if old_ff in FORM_FACTORS and b == FORM_FACTORS[old_ff][0]:
                    cat = FF_LABEL
                elif a and b == "":
                    cat = FF_LOOKUP
            elif col == "Compatibility" and (
                (a, b) == ("onvif profile s supported", "listed on Verkada hcl")
                or (a, b) == ("ONVIF Profile S Conformant", "Part of the HCL")
            ):
                cat = HCL_DATA
            elif col == "Notes" and (a, b) == ("", "unresearched"):
                cat = UNRESEARCHED
            elif col == "Lens Type" and a == "" and b in ("varifocal", "fixed"):
                cat = LENS_FIELD
            elif col in ("Verkada Equivalent", "Verkada Resolution"):
                if old_ff in FORM_FACTORS and FORM_FACTORS[old_ff][0] != old_ff and a == "":
                    cat = FF_NORM
                elif ctx.varifocal(k):
                    cat = LENS_NARROW
            note(cat, row=list(k), column=col, old=a, new=b)

    count_i = pos["Count"]
    old_pos = {k: i for i, (k, _) in enumerate(old_rows) if k in new}
    new_pos = {k: i for i, (k, _) in enumerate(new_rows) if k in old}
    unchanged = [k for k in old_pos if same(old[k][count_i], new[k][count_i])]
    order_same = sorted(unchanged, key=old_pos.get) == sorted(unchanged, key=new_pos.get)
    mfr_text = sum(1 for k in old.keys() & new.keys() if old[k][0] != new[k][0])
    return {
        "report": name,
        "old_rows": len(old_rows),
        "new_rows": len(new_rows),
        "old_repeated_rows": len(old_rows) - len(old),
        "new_repeated_rows": len(new_rows) - len(new),
        "rows_common": len(old.keys() & new.keys()),
        "manufacturer_text_differs": mfr_text,
        "same_order_among_unchanged_rows": order_same,
        "differences": len(diffs),
        "categories": {c: cats[c] for c in CATS if cats[c]},
        "detail": diffs,
    }


# ------------------------------------------------------------------ structure


def side_block(rows: list[list[object]], label: str) -> dict[str, object]:
    """The summary block right of a table: its label column is found by ``label``."""
    col = next((i for i, c in enumerate(rows[0]) if c == label), None)
    if col is None:
        return {}
    return {str(r[col]): r[col + 1] for r in rows if len(r) > col + 1 and r[col] is not None}


def _shape(ref: str) -> str:
    return re.sub(r"\d+", "N", ref)


def ccq_layout(path: Path) -> dict[str, object]:
    """The CCQ form layout, independent of how many rows the sheet has."""
    ws = openpyxl.load_workbook(path).worksheets[0]
    merges = sorted(str(m) for m in ws.merged_cells.ranges)
    return {
        "title": ws.title,
        "header": {c.coordinate: c.value for c in ws[1] if c.value is not None},
        "merge_shapes": sorted({_shape(m) for m in merges}),
        "merges_per_row": len(merges) / ws.max_row,
        "dropdowns": [
            (_shape(dv.formula1), _shape(str(dv.sqref)))
            for dv in ws.data_validations.dataValidation
        ],
        "narrow_columns": {
            k: v.width for k, v in ws.column_dimensions.items() if v.width and v.width < 5
        },
        "rows": ws.max_row,
    }


# ------------------------------------------------------------------ main


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-repo", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--skip-convert", action="store_true")
    args = ap.parse_args()
    work = args.work.resolve()
    old_repo = args.old_repo.resolve()
    old_py = old_repo / ".venv" / "bin" / "python"
    for d in ("old", "new", "in"):
        (work / d).mkdir(parents=True, exist_ok=True)
    bundle = work / "old.bundle.ndjson"

    env = {k: v for k, v in os.environ.items() if not k.startswith("CAMDB_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    new_env = dict(env, CAMDB_DATA_DIR=str(work / "data"), XDG_CONFIG_HOME=str(work / "cfg"))
    camdb = [sys.executable, "-m", "camdb"]

    if not args.skip_convert:
        conv = sh(
            [
                str(old_py),
                str(HERE / "couch_to_bundle.py"),
                "--old-repo",
                str(old_repo),
                "--out",
                str(bundle),
            ],
            work,
            env,
        )
        (work / "convert.json").write_text(conv.stderr)
        if (work / "data").exists():
            for p in sorted((work / "data").rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
        sh([*camdb, "import", "--bundle", str(bundle)], work, new_env)
        sh([*camdb, "hcl", "sync"], work, new_env)

    # Inputs: every converted third-party camera the old name table recognizes,
    # one row per model, plus the edge rows below.
    cams = []
    for line in bundle.read_text().splitlines():
        rec = json.loads(line)
        if rec["type"] == "camera" and rec["manufacturer"] != "Verkada":
            cams.append(rec)
    seen: set[Key] = set()
    rows: list[list[object]] = [["Name", "Manufacturer", "Model", "Qty"]]
    bom_rows: list[list[object]] = [["Name", "Manufacturer", "Model", "Qty"]]
    for i, c in enumerate(cams):
        key = (c["manufacturer"].casefold(), c["model"].casefold())
        if c["manufacturer"].casefold() not in OLD_KEYS or key in seen:
            continue
        seen.add(key)
        qty = 1 + i % 3
        rows.append([f"cam-{i}", c["manufacturer"], c["model"], qty])
        if "channel_count" in c["fields"]:
            bom_rows.append([f"cam-{i}", c["manufacturer"], c["model"], qty])
    # Edge rows: no model at all; a known manufacturer with no model; a
    # misspelling of a known manufacturer; a manufacturer neither tool knows; a
    # "model" that is a driver name both tools skip; a spelling that is only an
    # alias of a camera.
    extra: list[list[object]] = [
        ["spare-1", "", "", 2],
        ["spare-2", "Axis", "", 1],
        ["typo", "Axsi", "Q1", 1],
        ["unknown-mfr", "Acme Optics", "AO-9", 2],
        ["generic", "Hanwha", "Universal Driver", 4],
        ["alias-only", "Axis", "P3214-VE", 2],
    ]
    rows += extra
    # The alias row stays out of the bom input: the old bom aborts the whole
    # report (returns False, exit 0, no file) when any row is not found in its
    # database, and its bom lookup does not resolve also_matches aliases, so
    # that one row would leave no old bom output to diff at all. Alias
    # resolution is diffed in the compatibility, CCQ, and equivalents reports.
    bom_rows += [r for r in extra if r[0] != "alias-only"]
    inv = write_xlsx(work / "in" / "inv.xlsx", rows)
    inv_bom = write_xlsx(work / "in" / "inv_bom.xlsx", bom_rows)
    ctx = Context(bundle, {("axsi", "q1"), ("acme optics", "ao-9")})

    (work / "old" / "camdb.toml").write_text(
        "[column_mapping]\ncombined = false\nmanufacturer_column = 2\nmodel_column = 3\n"
        'ip_column = "none"\nmac_column = "none"\ninput_mode = "per-camera"\n'
    )
    (work / "new" / "camdb.toml").write_text(
        '[import]\nmanufacturer_column = "Manufacturer"\nmodel_column = "Model"\n'
        '[report]\nencoder_equivalent = "CD53-E"\n'
    )
    old_main = [str(old_py), str(old_repo / "main.py")]
    o, n = work / "old", work / "new"
    runs = {
        "compatibility": (
            ["compatibility-report", str(inv), "-o", str(o / "compat.xlsx")],
            ["report", "compatibility", str(inv), "-o", str(n / "compat.xlsx")],
        ),
        "ccq": (
            [
                "ccq-report",
                str(inv),
                "-o",
                str(o / "ccq.xlsx"),
                "--count-method",
                "column",
                "--count-column",
                "4",
            ],
            ["report", "ccq", str(inv), "-o", str(n / "ccq.xlsx"), "--count-column", "Qty"],
        ),
        "equivalents": (
            ["equivalents", str(inv), "-o", str(o / "equiv.xlsx")],
            ["report", "equivalents", str(inv), "-o", str(n / "equiv.xlsx")],
        ),
        "bom": (
            [
                "bom",
                str(inv_bom),
                "-o",
                str(o / "bom.xlsx"),
                "--count-method",
                "column",
                "--count-column",
                "4",
                "--encoder",
                "4",
                "--missing",
                "2",
            ],
            [
                "report",
                "bom",
                str(inv_bom),
                "-o",
                str(n / "bom.xlsx"),
                "--count-column",
                "Qty",
                "--encoder-mp",
                "4",
                "--missing-mp",
                "2",
            ],
        ),
        "bom-replace": (
            [
                "bom",
                str(inv_bom),
                "-o",
                str(o / "bom_rr.xlsx"),
                "--count-method",
                "column",
                "--count-column",
                "4",
                "--rrman",
                "axis,hanwha",
            ],
            [
                "report",
                "bom",
                str(inv_bom),
                "-o",
                str(n / "bom_rr.xlsx"),
                "--count-column",
                "Qty",
                "--replace",
                "axis,hanwha",
            ],
        ),
        "bom-replace-all": (
            [
                "bom",
                str(inv_bom),
                "-o",
                str(o / "bom_all.xlsx"),
                "--count-method",
                "column",
                "--count-column",
                "4",
                "--rrman",
                "all",
            ],
            [
                "report",
                "bom",
                str(inv_bom),
                "-o",
                str(n / "bom_all.xlsx"),
                "--count-column",
                "Qty",
                "--replace",
                "all",
            ],
        ),
    }
    logs: dict[str, dict[str, str]] = {}
    for name, (old_argv, new_argv) in runs.items():
        old_argv = [*old_argv, "--no-open"]
        logs[name] = {
            "old": sh([*old_main, *old_argv], o, env, answers=True).stdout,
            "new": sh([*camdb, *new_argv], n, new_env).stderr,
        }

    results: list[dict[str, object]] = []
    structure: list[dict[str, object]] = []

    def compare_structure(name: str, old: object, new: object, keys: tuple[str, ...] = ()) -> None:
        if isinstance(old, dict) and isinstance(new, dict):
            changed = sorted(
                k for k in old.keys() | new.keys() if old.get(k) != new.get(k) and k not in keys
            )
        else:
            changed = [] if old == new else ["value"]
        structure.append({"report": name, "old": old, "new": new, "changed": changed})

    def table(
        name: str,
        old_path: Path,
        new_path: Path,
        cols: tuple[int, ...],
        columns: list[str],
        sheet: str | None = None,
    ) -> None:
        orows, nrows = rows_of(old_path, sheet), rows_of(new_path, sheet)
        results.append(compare(name, keyed(orows, cols), keyed(nrows, cols), columns, ctx))
        oh, nh = header_of(orows), header_of(nrows)
        compare_structure(f"{name} columns", oh, nh)
        structure[-1]["added"] = [c for c in nh if c not in oh]
        structure[-1]["removed"] = [c for c in oh if c not in nh]

    # compatibility: 7 data columns; the new sheet adds a Research column.
    COMPAT = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Compatibility",
    ]
    table("compatibility", o / "compat.xlsx", n / "compat.xlsx", tuple(range(7)), COMPAT)
    compare_structure(
        "compatibility summary",
        side_block(rows_of(o / "compat.xlsx"), "Total models"),
        side_block(rows_of(n / "compat.xlsx"), "Total models"),
    )

    # ccq: A, B, D, G, H.
    CCQ = ["Manufacturer", "Model", "Compatibility", "Count", "Notes"]
    table("ccq", o / "ccq.xlsx", n / "ccq.xlsx", (0, 1, 3, 6, 7), CCQ)
    compare_structure(
        "ccq layout", ccq_layout(o / "ccq.xlsx"), ccq_layout(n / "ccq.xlsx"), ("rows",)
    )

    # equivalents: 9 data columns; the new sheet adds MSRP and Research columns.
    EQ = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Lens Type",
        "Verkada Equivalent",
        "Verkada Resolution",
    ]
    table("equivalents", o / "equiv.xlsx", n / "equiv.xlsx", tuple(range(9)), EQ)

    # bom: CC Cameras (10 columns; new adds Research) and Verkada Equivalents
    # (7; new adds MSRP and Research).
    BOM = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Stream Count",
        "Stream Units",
        "Total Streams",
        "Datasheet",
    ]
    VK = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Verkada Equivalent",
    ]
    for name, fname in (("bom", "bom.xlsx"), ("bom-replace", "bom_rr.xlsx")):
        table(f"{name} CC Cameras", o / fname, n / fname, tuple(range(10)), BOM, "CC Cameras")
        compare_structure(
            f"{name} CC summary",
            side_block(rows_of(o / fname, "CC Cameras"), "CC Bom"),
            side_block(rows_of(n / fname, "CC Cameras"), "CC Bom"),
        )
    for name, fname in (("bom-replace", "bom_rr.xlsx"), ("bom-replace-all", "bom_all.xlsx")):
        table(
            f"{name} Verkada Equivalents",
            o / fname,
            n / fname,
            tuple(range(7)),
            VK,
            "Verkada Equivalents",
        )
        compare_structure(
            f"{name} Verkada counts",
            side_block(rows_of(o / fname, "Verkada Equivalents"), "Verkada Model"),
            side_block(rows_of(n / fname, "Verkada Equivalents"), "Verkada Model"),
        )
    for name, fname in (
        ("bom", "bom.xlsx"),
        ("bom-replace", "bom_rr.xlsx"),
        ("bom-replace-all", "bom_all.xlsx"),
    ):
        compare_structure(
            f"{name} sheets",
            openpyxl.load_workbook(o / fname).sheetnames,
            openpyxl.load_workbook(n / fname).sheetnames,
        )
        structure[-1]["added"] = sorted(set(structure[-1]["new"]) - set(structure[-1]["old"]))
        structure[-1]["removed"] = sorted(set(structure[-1]["old"]) - set(structure[-1]["new"]))

    # Console: both tools report the generic "model" as skipped.
    generic = {
        "old": "generic" in logs["compatibility"]["old"].lower(),
        "new": "generic" in logs["compatibility"]["new"].lower(),
    }
    structure.append(
        {
            "report": "generic-name row skipped",
            "old": generic["old"],
            "new": generic["new"],
            "changed": [] if all(generic.values()) else ["no"],
        }
    )

    (work / "diff.json").write_text(json.dumps(results, indent=2, default=str))
    (work / "structure.json").write_text(json.dumps(structure, indent=2, default=str))
    (work / "logs.json").write_text(json.dumps(logs, indent=2))

    total: Counter[str] = Counter()
    print(
        f"inputs: {len(rows) - 1} rows ({len(bom_rows) - 1} on the bom input);"
        f" {len(seen)} converted models + {len(extra)} edge rows"
    )
    for r in results:
        print(
            f"\n{r['report']}: {r['old_rows']} old rows ({r['old_repeated_rows']} repeat a"
            f" model), {r['new_rows']} new rows ({r['new_repeated_rows']} repeat),"
            f" {r['rows_common']} common, {r['differences']} difference(s)"
        )
        print(
            f"    manufacturer text differs on {r['manufacturer_text_differs']} common"
            f" row(s); same order among unchanged rows:"
            f" {r['same_order_among_unchanged_rows']}"
        )
        for c, v in r["categories"].items():
            print(f"    {v:4d}  {c}")
        total.update(r["categories"])
    print("\nstructure:")
    for s in structure:
        print(
            f"    {s['report']}: {'same' if not s['changed'] else 'DIFFERENT ' + str(s['changed'])}"
        )
        if s["changed"]:
            print(f"        old: {s['old']}")
            print(f"        new: {s['new']}")
    print("\ntotal by category:")
    for c in CATS:
        if total[c]:
            print(f"    {total[c]:4d}  {c}")
    print(f"\ndetail: {work / 'diff.json'}")
    if total[UNEXPLAINED]:
        for r in results:
            for d in r["detail"]:
                if d["category"] == UNEXPLAINED:
                    print(f"UNEXPLAINED {r['report']}: {json.dumps(d, default=str)}")
        raise SystemExit(f"{total[UNEXPLAINED]} unexplained difference(s)")


if __name__ == "__main__":
    main()
