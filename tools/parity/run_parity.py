"""Dev-only parity check (docs/acceptance.md, M3): old tool vs camdb on the same inputs.

1. Convert the old CouchDB data to a bundle (couch_to_bundle.py, under the
   old tool's interpreter) and load it into a fresh camdb data dir with
   ``camdb import --bundle``; sync the HCL.
2. Build input spreadsheets from the converted cameras (model names only).
3. Run every old report and the matching camdb report on the same inputs.
4. Diff row data, classification, and the CCQ layout; write a JSON diff.

Everything is written under --work (outside the repo). Nothing here is
committed output: the old data includes customer notes.

    uv run python tools/parity/run_parity.py --old-repo ~/code/camdb --work /tmp/parity
"""

import argparse
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import openpyxl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from couch_to_bundle import FORM_FACTORS  # noqa: E402

OLD_KEYS = {
    "panasonic", "axis", "hanwha", "sony", "vivotek", "bosch", "advidia", "2n",
    "aiphone", "arecont", "avigilon", "triton", "hikvision", "interlogix",
}  # manufacturers the old tool's name table recognizes


def sh(argv: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        argv, cwd=cwd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
        check=False, timeout=600,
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


def norm_ff(v: object) -> object:
    if isinstance(v, str) and v.strip().lower() in FORM_FACTORS:
        return FORM_FACTORS[v.strip().lower()][0]
    return v or ""


def blank(v: object) -> object:
    return "" if v is None else v


def keyed(rows: list[list[object]], ncols: int) -> list[tuple[tuple[str, str], list[object]]]:
    out = []
    for r in rows[1:]:
        cells = [blank(c) for c in r[:ncols]] + [""] * max(0, ncols - len(r))
        if not any(cells[:3]):
            continue
        out.append(((str(cells[0]).casefold(), str(cells[1])), cells))
    return out


def compare(
    name: str,
    old: list[tuple[tuple[str, str], list[object]]],
    new: list[tuple[tuple[str, str], list[object]]],
    columns: list[str],
    normalize: dict[int, object] | None = None,
) -> dict[str, object]:
    normalize = normalize or {}
    o, n = dict(old), dict(new)
    diffs: list[dict[str, object]] = []
    kinds: Counter[str] = Counter()
    for k in o.keys() - n.keys():
        diffs.append({"row": list(k), "only": "old", "old": o[k]})
        kinds["row only in old"] += 1
    for k in n.keys() - o.keys():
        diffs.append({"row": list(k), "only": "new", "new": n[k]})
        kinds["row only in new"] += 1
    for k in sorted(o.keys() & n.keys()):
        for i, col in enumerate(columns):
            if i < 2:
                continue
            a, b = o[k][i], n[k][i]
            f = normalize.get(i)
            if f is not None:
                a, b = f(a), f(b)  # type: ignore[operator]
            if a != b and not (isinstance(a, int | float) and isinstance(b, int | float) and float(a) == float(b)):
                diffs.append({"row": list(k), "column": col, "old": o[k][i], "new": n[k][i]})
                kinds[f"{col}: {a!r} -> {b!r}"] += 1
    order_same = [k for k, _ in old if k in n] == [k for k, _ in new if k in o]
    return {
        "report": name,
        "old_rows": len(old),
        "new_rows": len(new),
        "same_order": order_same,
        "differences": len(diffs),
        "kinds": dict(kinds.most_common()),
        "detail": diffs,
    }


def side_block(rows: list[list[object]], col: int) -> dict[str, object]:
    out = {}
    for r in rows:
        if len(r) > col + 1 and isinstance(r[col], str):
            out[r[col]] = r[col + 1]
    return out


def ccq_layout(path: Path) -> dict[str, object]:
    ws = openpyxl.load_workbook(path).worksheets[0]
    merged = sorted(str(m) for m in ws.merged_cells.ranges)
    return {
        "title": ws.title,
        "header": {c.coordinate: c.value for c in ws[1] if c.value is not None},
        "merged_row2": [m for m in merged if m.endswith("2") and not m.endswith("12")],
        "merged_count": len(merged),
        "dropdowns": [(dv.formula1, str(dv.sqref)) for dv in ws.data_validations.dataValidation],
        "narrow_columns": {k: v.width for k, v in ws.column_dimensions.items() if v.width and v.width < 5},
        "rows": ws.max_row,
    }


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
        sh([str(old_py), str(HERE / "couch_to_bundle.py"), "--old-repo", str(old_repo),
            "--out", str(bundle)], work, env)
        if (work / "data").exists():
            for p in sorted((work / "data").rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
        sh([*camdb, "import", "--bundle", str(bundle)], work, new_env)
        sh([*camdb, "hcl", "sync"], work, new_env)

    # Inputs: every converted third-party camera the old name table recognizes.
    cams = []
    for line in bundle.read_text().splitlines():
        rec = json.loads(line)
        if rec["type"] == "camera" and rec["manufacturer"] != "Verkada":
            cams.append(rec)
    seen: set[tuple[str, str]] = set()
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
    # Edge rows: blank model, a manufacturer typo, a manufacturer neither tool knows.
    extra = [["spare-1", "", "", 2], ["spare-2", "Axis", "", 1], ["typo", "Axsi", "Q1", 1]]
    rows += extra + [["unknown-mfr", "Acme Optics", "AO-9", 2]]
    bom_rows += extra[:2]
    inv = write_xlsx(work / "in" / "inv.xlsx", rows)
    inv_bom = write_xlsx(work / "in" / "inv_bom.xlsx", bom_rows)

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
            ["ccq-report", str(inv), "-o", str(o / "ccq.xlsx"), "--count-method", "column",
             "--count-column", "4"],
            ["report", "ccq", str(inv), "-o", str(n / "ccq.xlsx"), "--count-column", "Qty"],
        ),
        "equivalents": (
            ["equivalents", str(inv), "-o", str(o / "equiv.xlsx")],
            ["report", "equivalents", str(inv), "-o", str(n / "equiv.xlsx")],
        ),
        "bom": (
            ["bom", str(inv_bom), "-o", str(o / "bom.xlsx"), "--count-method", "column",
             "--count-column", "4", "--encoder", "4", "--missing", "2"],
            ["report", "bom", str(inv_bom), "-o", str(n / "bom.xlsx"), "--count-column", "Qty",
             "--encoder-mp", "4", "--missing-mp", "2"],
        ),
        "bom-replace": (
            ["bom", str(inv_bom), "-o", str(o / "bom_rr.xlsx"), "--count-method", "column",
             "--count-column", "4", "--rrman", "axis,hanwha"],
            ["report", "bom", str(inv_bom), "-o", str(n / "bom_rr.xlsx"), "--count-column",
             "Qty", "--replace", "axis,hanwha"],
        ),
        "bom-replace-all": (
            ["bom", str(inv_bom), "-o", str(o / "bom_all.xlsx"), "--count-method", "column",
             "--count-column", "4", "--rrman", "all"],
            ["report", "bom", str(inv_bom), "-o", str(n / "bom_all.xlsx"), "--count-column",
             "Qty", "--replace", "all"],
        ),
    }
    logs = {}
    for name, (old_argv, new_argv) in runs.items():
        old_argv = [*old_argv, "--no-open"]
        logs[name] = {
            "old": sh([*old_main, *old_argv], o, env).stdout[-4000:],
            "new": sh([*camdb, *new_argv], n, new_env).stderr[-4000:],
        }

    results = []
    ff = {5: norm_ff}
    compat_cols = ["Manufacturer", "Model", "Count", "Resolution", "Environment", "Form Factor",
                   "Compatibility"]
    results.append(compare("compatibility", keyed(rows_of(o / "compat.xlsx"), 7),
                           keyed(rows_of(n / "compat.xlsx"), 7), compat_cols, ff))
    old_c, new_c = rows_of(o / "compat.xlsx"), rows_of(n / "compat.xlsx")
    results.append({"report": "compatibility summary", "old": side_block(old_c, 8),
                    "new": side_block(new_c, 9)})

    def ccq_rows(path: Path) -> list[tuple[tuple[str, str], list[object]]]:
        out = []
        for r in rows_of(path)[1:]:
            cells = [blank(r[0]), blank(r[1]), blank(r[3]), blank(r[6]), blank(r[7])]
            out.append(((str(cells[0]).casefold(), str(cells[1])), cells))
        return out

    results.append(compare("ccq", ccq_rows(o / "ccq.xlsx"), ccq_rows(n / "ccq.xlsx"),
                           ["Manufacturer", "Model", "Compatibility", "Count", "Notes"]))
    results.append({"report": "ccq layout", "old": ccq_layout(o / "ccq.xlsx"),
                    "new": ccq_layout(n / "ccq.xlsx")})

    eq_cols = ["Manufacturer", "Model", "Count", "Resolution", "Environment", "Form Factor",
               "Lens Type", "Verkada Equivalent", "Verkada Resolution"]
    results.append(compare("equivalents", keyed(rows_of(o / "equiv.xlsx"), 9),
                           keyed(rows_of(n / "equiv.xlsx"), 9), eq_cols, ff))

    bom_cols = ["Manufacturer", "Model", "Count", "Resolution", "Environment", "Form Factor",
                "Stream Count", "Stream Units", "Total Streams", "Datasheet"]
    for name, fname in (("bom", "bom.xlsx"), ("bom-replace", "bom_rr.xlsx")):
        ob, nb = rows_of(o / fname, "CC Cameras"), rows_of(n / fname, "CC Cameras")
        results.append(compare(f"{name} CC Cameras", keyed(ob, 10), keyed(nb, 10), bom_cols, ff))
        results.append({"report": f"{name} CC summary", "old": side_block(ob, 11),
                        "new": side_block(nb, 12)})
    vk_cols = ["Manufacturer", "Model", "Count", "Resolution", "Environment", "Form Factor",
               "Verkada Equivalent"]
    for name, fname in (("bom-replace", "bom_rr.xlsx"), ("bom-replace-all", "bom_all.xlsx")):
        ov = rows_of(o / fname, "Verkada Equivalents")
        nv = rows_of(n / fname, "Verkada Equivalents")
        results.append(compare(f"{name} Verkada Equivalents", keyed(ov, 7), keyed(nv, 7),
                               vk_cols, ff))
        results.append({
            "report": f"{name} Verkada counts",
            "old": {r[8]: r[9] for r in ov[1:] if len(r) > 9 and r[8]},
            "new": {r[10]: r[11] for r in nv[1:] if len(r) > 11 and r[10]},
        })
        results.append({"report": f"{name} sheets",
                        "old": openpyxl.load_workbook(o / fname).sheetnames,
                        "new": openpyxl.load_workbook(n / fname).sheetnames})

    (work / "diff.json").write_text(json.dumps(results, indent=2, default=str))
    (work / "logs.json").write_text(json.dumps(logs, indent=2))
    for r in results:
        if "differences" in r:
            print(f"{r['report']}: {r['old_rows']} old rows, {r['new_rows']} new rows,"
                  f" {r['differences']} difference(s), same order: {r['same_order']}")
            for k, v in list(r["kinds"].items())[:25]:
                print(f"    {v:4d}  {k}")
        else:
            same = r["old"] == r["new"]
            print(f"{r['report']}: {'same' if same else 'DIFFERENT'}")
            if not same:
                print(f"    old: {r['old']}\n    new: {r['new']}")
    print(f"inputs: {len(rows) - 1} rows ({len(bom_rows) - 1} for bom); diff: {work / 'diff.json'}")


if __name__ == "__main__":
    main()
