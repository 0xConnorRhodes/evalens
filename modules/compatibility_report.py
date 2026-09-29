import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from modules.bom import _lookup_camera, _resolution_display
from modules.couch import COUCH_COLL, COUCH_DB, CouchClient
from modules.camera_processing import (
    dedup_per_stream_rows,
    extract_cameras,
    load_spreadsheet,
    print_camera_summary,
    prompt_columns,
    resolve_count_method,
)
from modules.config import load_config

COMPATIBILITY_COLUMN = 7

_COLOR_HEX = {
    "green": "C6EFCE",
    "yellow": "FFEB9C",
    "red": "FFC7CE",
}

_HEADER_FONT = Font(size=16, bold=True)
_BODY_FONT = Font(size=16)
# Column width units are relative to the size-11 default font; scale so the
# 16pt body text actually fits (what Excel's double-click auto-fit would do).
_WIDTH_SCALE = 16 / 11


def _compatibility_fills():
    """Return {compatibility_value: PatternFill} from config.toml color groups."""
    cfg = load_config().get("output_files", {}).get("compatibility_report", {})
    fills = {}
    for color, values in cfg.items():
        hex_ = _COLOR_HEX.get(color.lower())
        if not hex_:
            continue
        fill = PatternFill(fill_type="solid", fgColor=hex_)
        for value in values:
            fills[value] = fill
    return fills


def _apply_compat_fill(ws, fills, compat):
    fill = fills.get(compat)
    if fill:
        ws.cell(row=ws.max_row, column=COMPATIBILITY_COLUMN).fill = fill


SUMMARY_LABEL_COLUMN = 9  # I — one blank column (H) separates it from the table
SUMMARY_VALUE_COLUMN = 10  # J


def _write_summary_section(ws, compat_models, compat_totals, fills):
    """Write model/camera-count summary to the right of the main table."""
    categories = [
        ("Known compatible", ["listed on Verkada hcl", "onvif profile s supported"]),
        ("Requires onsite testing", ["onvif profiles unspecified", "rtsp supported"]),
        ("Not compatible", ["not compatible"]),
    ]

    rows = [
        ("Total models", sum(compat_models.values()), None),
        ("Total cameras", sum(compat_totals.values()), None),
    ]
    for label, keys in categories:
        models = sum(compat_models.get(k, 0) for k in keys)
        cameras = sum(compat_totals.get(k, 0) for k in keys)
        fill = fills.get(keys[0])
        rows.append((f"{label} models", models, fill))
        rows.append((f"{label} cameras", cameras, fill))

    for r, (label, value, fill) in enumerate(rows, start=1):
        label_cell = ws.cell(row=r, column=SUMMARY_LABEL_COLUMN, value=label)
        value_cell = ws.cell(row=r, column=SUMMARY_VALUE_COLUMN, value=value)
        if fill:
            label_cell.fill = fill
            value_cell.fill = fill


def _format_sheet(ws):
    """Apply font sizing/bold header and auto-fit columns to their text."""
    for row in ws.iter_rows():
        for cell in row:
            cell.font = _BODY_FONT
    for col in range(1, COMPATIBILITY_COLUMN + 1):
        ws.cell(row=1, column=col).font = _HEADER_FONT

    # Bold the summary labels (text descriptions beside the counts).
    for row in ws.iter_rows(min_col=SUMMARY_LABEL_COLUMN, max_col=SUMMARY_LABEL_COLUMN):
        cell = row[0]
        if cell.value is not None:
            cell.font = _HEADER_FONT

    for column_cells in ws.columns:
        letter = column_cells[0].column_letter
        longest = max(
            (len(str(c.value)) for c in column_cells if c.value is not None),
            default=0,
        )
        ws.column_dimensions[letter].width = longest * _WIDTH_SCALE + 2


def _compatibility(doc):
    """Classify a camera doc against the Verkada compatibility ladder."""
    if not doc:
        return "not compatible"
    if (doc.get("verkada_hcl") or {}).get("listed"):
        return "listed on Verkada hcl"
    onvif = doc.get("onvif") or {}
    if onvif.get("status") == "supported" and "S" in (onvif.get("profiles") or []):
        return "onvif profile s supported"
    if onvif.get("status") == "unspecified":
        return "onvif profiles unspecified"
    if (doc.get("rtsp") or {}).get("supported"):
        return "rtsp supported"
    return "not compatible"


def collect_cameras(input_file, count_method="rows", count_column=None):
    """Load a BOM spreadsheet and aggregate cameras by (manufacturer, model).

    Prompts interactively for column mapping (and for the count method when
    ``count_method`` is None). Returns a dict with ``cameras``, ``missing``,
    ``unmatched`` (raw entries from extract_cameras), ``mfr_col``,
    ``model_col`` and ``count_col``, or ``None`` when the file has no data.
    """
    rows = load_spreadsheet(input_file)

    if not rows:
        print(f"Error: {input_file} is empty")
        return None

    headers = [str(h or "").strip() for h in rows[0]]
    data_rows = rows[1:]

    if not data_rows:
        print(f"Error: {input_file} has headers but no data rows")
        return None

    mfr_col, model_col, _ip_col, _mac_col, input_mode = prompt_columns(
        headers, data_rows
    )

    count_method, count_col = resolve_count_method(
        count_method, count_column, headers, data_rows
    )

    if input_mode == "per-stream":
        skip_cols = {mfr_col, model_col}
        if _ip_col is not None:
            skip_cols.add(_ip_col)
        if _mac_col is not None:
            skip_cols.add(_mac_col)
        name_col = next(
            (i for i in range(len(headers)) if i not in skip_cols), None
        )
        data_rows = dedup_per_stream_rows(data_rows, name_col, mfr_col, model_col)

    missing_cameras = []
    cameras, unmatched, _ = extract_cameras(
        data_rows,
        mfr_col,
        model_col,
        count=True,
        filepath=Path(input_file).name,
        missing=missing_cameras,
        count_col=count_col,
    )

    print_camera_summary(cameras)

    return {
        "cameras": cameras,
        "missing": missing_cameras,
        "unmatched": unmatched,
        "mfr_col": mfr_col,
        "model_col": model_col,
        "count_col": count_col,
    }


def _process_single_report(input_file, output_path, no_open, coll):
    collected = collect_cameras(input_file)
    if collected is None:
        return False
    cameras = collected["cameras"]
    missing_cameras = collected["missing"]

    # Items whose manufacturer could not be recognized are aggregated by their
    # raw value so each unique string is reported once with a count.
    unmatched_counts = defaultdict(int)
    for entry in collected["unmatched"]:
        unmatched_counts[entry["value"]] += 1

    out_headers = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Environment",
        "Form Factor",
        "Compatibility",
    ]

    wb = Workbook()
    ws = wb.active
    ws.title = "Compatibility Report"
    ws.append(out_headers)

    fills = _compatibility_fills()
    compat_counts = defaultdict(int)
    compat_models = defaultdict(int)
    compat_totals = defaultdict(int)
    no_db_entry = []

    for (manufacturer, model), count in sorted(cameras.items(), key=lambda x: -x[1]):
        doc = _lookup_camera(coll, manufacturer, model)
        if doc:
            resolution = _resolution_display(doc.get("resolution"))
            form_factor = doc.get("form_factor") or ""
            matched_model = doc.get("model", model)
            environment = doc.get("environment") or ""
        else:
            resolution = "NOT FOUND"
            form_factor = "NOT FOUND"
            matched_model = model
            environment = ""
            no_db_entry.append((manufacturer, model))
        compat = _compatibility(doc)

        ws.append(
            [
                manufacturer,
                matched_model,
                count,
                resolution,
                environment,
                form_factor,
                compat,
            ]
        )
        _apply_compat_fill(ws, fills, compat)
        compat_counts[compat] += 1
        compat_models[compat] += 1
        compat_totals[compat] += count

    # Blank rows (missing model info) — aggregated into a single row.
    blank_count = len(missing_cameras)
    if blank_count:
        ws.append(["", "BLANK", blank_count, "", "", "", "not compatible"])
        _apply_compat_fill(ws, fills, "not compatible")
        compat_models["not compatible"] += 1
        compat_totals["not compatible"] += blank_count

    # Unmatched rows — one per unique unrecognized value.
    for value, count in sorted(unmatched_counts.items(), key=lambda x: -x[1]):
        ws.append(["", value, count, "", "", "", "not compatible"])
        _apply_compat_fill(ws, fills, "not compatible")
        compat_models["not compatible"] += 1
        compat_totals["not compatible"] += count

    _write_summary_section(ws, compat_models, compat_totals, fills)

    if no_db_entry:
        print("\nNo database entry found for:")
        for mfr, model in sorted(no_db_entry):
            print(f"  - {mfr} {model}")

    print("\nCompatibility summary:")
    for compat, c in sorted(compat_counts.items(), key=lambda x: -x[1]):
        print(f"  {compat}: {c}")

    if blank_count:
        print(f"\nBlank items: {blank_count}")
        for entry in missing_cameras:
            file_label = entry["file"] or "(unknown file)"
            print(f"  - {file_label}, row {entry['row']}: {entry['label']}")

    if unmatched_counts:
        print("\nUnmatched items:")
        for value, count in sorted(unmatched_counts.items(), key=lambda x: -x[1]):
            print(f'  "{value}": {count}')

    if output_path is None:
        output_path = "compatibility_report.xlsx"

    _format_sheet(ws)
    wb.save(output_path)
    total_rows = len(cameras) + (1 if blank_count else 0) + len(unmatched_counts)
    print(f"\nWrote {output_path} with {total_rows} rows.")

    if not no_open:
        subprocess.run(["open", output_path])

    return True


def cmd_compatibility_report(args, coll=None):
    input_path = Path(args.input_path)

    if input_path.is_file():
        owns_client = coll is None
        if owns_client:
            client = CouchClient()
            coll = client[COUCH_DB][COUCH_COLL]
        _process_single_report(str(input_path), args.output, args.no_open, coll)
        if owns_client:
            client.close()
    elif input_path.is_dir():
        xlsx_files = sorted(input_path.glob("*.xlsx"))
        if not xlsx_files:
            print(f"No .xlsx files found in {input_path}")
            sys.exit(1)

        out_dir = input_path / "CompatibilityReports"
        out_dir.mkdir(exist_ok=True)

        owns_client = coll is None
        if owns_client:
            client = CouchClient()
            coll = client[COUCH_DB][COUCH_COLL]

        print(f"Processing {len(xlsx_files)} spreadsheet(s) in {input_path}...\n")

        for xlsx_file in xlsx_files:
            output = str(out_dir / xlsx_file.name)
            print(f"--- {xlsx_file.name} ---")
            _process_single_report(str(xlsx_file), output, True, coll)
            print()

        if owns_client:
            client.close()

        if not args.no_open:
            subprocess.run(["open", str(out_dir)])
    else:
        print(f"Error: {input_path} is not a file or directory")
        sys.exit(1)
