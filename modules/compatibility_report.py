import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from pymongo import MongoClient

from modules.bom import _lookup_camera, _resolution_display
from modules.camera_processing import (
    MONGO_COLL,
    MONGO_DB,
    MONGO_URI,
    dedup_per_stream_rows,
    extract_cameras,
    load_spreadsheet,
    print_camera_summary,
    prompt_columns,
)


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


def _process_single_report(input_file, output_path, no_open, coll):
    rows = load_spreadsheet(input_file)

    if not rows:
        print(f"Error: {input_file} is empty")
        return False

    headers = [str(h or "").strip() for h in rows[0]]
    data_rows = rows[1:]

    if not data_rows:
        print(f"Error: {input_file} has headers but no data rows")
        return False

    mfr_col, model_col, _ip_col, _mac_col, input_mode = prompt_columns(
        headers, data_rows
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
    )

    print_camera_summary(cameras)

    # Items whose manufacturer could not be recognized are aggregated by their
    # raw value so each unique string is reported once with a count.
    unmatched_counts = defaultdict(int)
    for entry in unmatched:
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

    compat_counts = defaultdict(int)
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
        compat_counts[compat] += 1

    # Blank rows (missing model info) — aggregated into a single row.
    blank_count = len(missing_cameras)
    if blank_count:
        ws.append(["", "BLANK", blank_count, "", "", "", "not compatible"])

    # Unmatched rows — one per unique unrecognized value.
    for value, count in sorted(unmatched_counts.items(), key=lambda x: -x[1]):
        ws.append(["", value, count, "", "", "", "not compatible"])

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
            client = MongoClient(MONGO_URI)
            coll = client[MONGO_DB][MONGO_COLL]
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
            client = MongoClient(MONGO_URI)
            coll = client[MONGO_DB][MONGO_COLL]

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
