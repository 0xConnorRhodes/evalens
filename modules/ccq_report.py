"""Command Connector Qualification (CCQ) form inventory report.

Produces a sheet laid out like Section IV of the Verkada CCQ form
(Manufacturer | Model | Compatibility | Firmware | Count | Additional Notes,
with Model and Firmware spanning two merged columns) so rows can be copied
straight into the form.
"""

import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from modules.bom import _datasheet_display, _lookup_camera
from modules.compatibility_report import collect_cameras
from modules.couch import COUCH_COLL, COUCH_DB, CouchClient

HCL = "Part of the HCL"
RTSP_HCL = "Validated RTSP Camera in HCL"
ONVIF_S = "ONVIF Profile S Conformant"
ONVIF_UNSPECIFIED = "ONVIF support listed. Profile not specified"
UNKNOWN = "Unknown"

CCQ_OPTIONS = [HCL, RTSP_HCL, ONVIF_S, ONVIF_UNSPECIFIED, UNKNOWN]

# Form column layout (1-indexed): A, B:C, D, E:F, G, H
MFR_COL = 1
MODEL_COL = 2
COMPAT_COL = 4
FIRMWARE_COL = 5
COUNT_COL = 7
NOTES_COL = 8
MERGED = [(MODEL_COL, MODEL_COL + 1), (FIRMWARE_COL, FIRMWARE_COL + 1)]

HEADERS = {
    MFR_COL: "Manufacturer",
    MODEL_COL: "Model",
    COMPAT_COL: "Compatibility",
    FIRMWARE_COL: "Firmware",
    COUNT_COL: "Count",
    NOTES_COL: "Additional Notes",
}

_HEADER_FONT = Font(bold=True)


def ccq_compatibility(doc):
    """Map a camera doc onto the CCQ form's compatibility dropdown values.

    The HCL data we sync has no RTSP-vs-ONVIF distinction, so HCL-listed
    cameras are always reported as "Part of the HCL".
    """
    if not doc:
        return UNKNOWN
    if (doc.get("verkada_hcl") or {}).get("listed"):
        return HCL
    onvif = doc.get("onvif") or {}
    if onvif.get("status") == "supported" and "S" in (onvif.get("profiles") or []):
        return ONVIF_S
    if onvif.get("status") == "unspecified":
        return ONVIF_UNSPECIFIED
    return UNKNOWN


def _cell_str(row, col):
    if col is None or col >= len(row):
        return ""
    return str(row[col] or "").strip()


def _unmatched_items(collected):
    """Aggregate unrecognized-manufacturer rows by their raw (mfr, model)."""
    items = defaultdict(int)
    mfr_col = collected["mfr_col"]
    model_col = collected["model_col"]
    count_col = collected["count_col"]
    for entry in collected["unmatched"]:
        row = entry["full_row"]
        if model_col is None:
            key = ("", entry["value"])
        else:
            key = (_cell_str(row, mfr_col), _cell_str(row, model_col))
        if count_col is None:
            items[key] += 1
        else:
            try:
                items[key] += int(float(_cell_str(row, count_col) or 0))
            except ValueError:
                items[key] += 0
    return items


def _write_row(ws, r, values):
    for col, value in values.items():
        ws.cell(row=r, column=col, value=value)
    for start, end in MERGED:
        ws.merge_cells(start_row=r, start_column=start, end_row=r, end_column=end)


def build_ccq_rows(collected, coll):
    """Return a list of row dicts {col: value} plus (mfr, model) with no doc."""
    rows = []
    no_db_entry = []
    cameras = collected["cameras"]
    for (manufacturer, model), count in sorted(cameras.items(), key=lambda x: -x[1]):
        doc = _lookup_camera(coll, manufacturer, model)
        if not doc:
            no_db_entry.append((manufacturer, model))
        rows.append(
            {
                MFR_COL: manufacturer.title(),
                MODEL_COL: (doc or {}).get("model", model),
                COMPAT_COL: ccq_compatibility(doc),
                FIRMWARE_COL: "",
                COUNT_COL: count,
                NOTES_COL: _datasheet_display(doc),
            }
        )

    for (mfr, model), count in sorted(
        _unmatched_items(collected).items(), key=lambda x: -x[1]
    ):
        rows.append(
            {
                MFR_COL: mfr,
                MODEL_COL: model,
                COMPAT_COL: UNKNOWN,
                FIRMWARE_COL: "",
                COUNT_COL: count,
                NOTES_COL: "",
            }
        )

    missing = collected["missing"]
    if missing:
        if collected["count_col"] is None:
            blank_count = len(missing)
        else:
            blank_count = sum(entry["count"] for entry in missing)
        rows.append(
            {
                MFR_COL: "",
                MODEL_COL: "BLANK",
                COMPAT_COL: UNKNOWN,
                FIRMWARE_COL: "",
                COUNT_COL: blank_count,
                NOTES_COL: "",
            }
        )
    return rows, no_db_entry


def write_ccq_workbook(rows, output_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "CCQ Inventory"

    _write_row(ws, 1, HEADERS)
    for col in HEADERS:
        ws.cell(row=1, column=col).font = _HEADER_FONT

    for r, values in enumerate(rows, start=2):
        _write_row(ws, r, values)
        link = values.get(NOTES_COL)
        if link:
            ws.cell(row=r, column=NOTES_COL).hyperlink = link

    if rows:
        dv = DataValidation(
            type="list",
            formula1='"' + ",".join(CCQ_OPTIONS) + '"',
            allow_blank=True,
        )
        ws.add_data_validation(dv)
        dv.add(f"D2:D{len(rows) + 1}")

    widths = defaultdict(int)
    for values in [HEADERS, *rows]:
        for col, value in values.items():
            widths[col] = max(widths[col], len(str(value or "")))
    for col in range(1, NOTES_COL + 1):
        letter = get_column_letter(col)
        if any(col == end for _, end in MERGED):
            width = 4
        else:
            width = widths[col] + 2
        ws.column_dimensions[letter].width = width

    wb.save(output_path)


def _process_single_ccq(input_file, output_path, no_open, coll,
                        count_method=None, count_column=None):
    collected = collect_cameras(input_file, count_method, count_column)
    if collected is None:
        return False

    rows, no_db_entry = build_ccq_rows(collected, coll)

    if no_db_entry:
        print("\nNo database entry found for:")
        for mfr, model in sorted(no_db_entry):
            print(f"  - {mfr} {model}")

    totals = defaultdict(lambda: [0, 0])
    for values in rows:
        totals[values[COMPAT_COL]][0] += 1
        totals[values[COMPAT_COL]][1] += values[COUNT_COL]
    print("\nCCQ compatibility summary (models / cameras):")
    for option in CCQ_OPTIONS:
        if option in totals:
            models, cams = totals[option]
            print(f"  {option}: {models} / {cams}")

    if output_path is None:
        output_path = "ccq_report.xlsx"
    write_ccq_workbook(rows, output_path)
    total_cams = sum(v[COUNT_COL] for v in rows)
    print(f"\nWrote {output_path} with {len(rows)} rows ({total_cams} cameras).")

    if not no_open:
        subprocess.run(["open", output_path])
    return True


def cmd_ccq_report(args, coll=None):
    input_path = Path(args.input_path)
    if not input_path.is_file():
        print(f"Error: {input_path} is not a file")
        sys.exit(1)

    owns_client = coll is None
    if owns_client:
        client = CouchClient()
        coll = client[COUCH_DB][COUCH_COLL]
    try:
        _process_single_ccq(
            str(input_path),
            args.output,
            args.no_open,
            coll,
            count_method=args.count_method,
            count_column=args.count_column,
        )
    finally:
        if owns_client:
            client.close()
