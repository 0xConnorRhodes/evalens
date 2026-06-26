import subprocess
import sys
import warnings
from html import escape
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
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
from modules.verkada_matcher import find_verkada_equivalent

_HEADER_FONT = Font(size=16, bold=True)
_BODY_FONT = Font(size=16)
# Column width units are relative to the size-11 default font; scale so the
# 16pt body text actually fits (what Excel's double-click auto-fit would do).
_WIDTH_SCALE = 16 / 11


def _format_sheet(ws):
    """Apply font sizing/bold header and auto-fit columns to their text."""
    for row in ws.iter_rows():
        for cell in row:
            cell.font = _BODY_FONT
    for cell in ws[1]:
        cell.font = _HEADER_FONT

    for column_cells in ws.columns:
        letter = column_cells[0].column_letter
        longest = max(
            (len(str(c.value)) for c in column_cells if c.value is not None),
            default=0,
        )
        ws.column_dimensions[letter].width = longest * _WIDTH_SCALE + 2


def _write_email_html(verkada_links, output_path):
    """Write email.html: an unordered list of unique Verkada models, each
    linking to its datasheet URL from the verkada collection."""
    lines = ["<ul>"]
    for model in sorted(verkada_links):
        datasheet = verkada_links[model]
        safe_model = escape(model)
        if datasheet:
            href = escape(datasheet, quote=True)
            lines.append(f'  <li><a href="{href}">{safe_model}</a></li>')
        else:
            lines.append(f"  <li>{safe_model}</li>")
    lines.append("</ul>")

    email_path = Path(output_path).parent / "email.html"
    email_path.write_text("\n".join(lines) + "\n")
    return email_path


def _process_single_report(input_file, output_path, no_open, coll, client):
    verkada_coll = coll.database["verkada"]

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
        name_col = next((i for i in range(len(headers)) if i not in skip_cols), None)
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
        "Lens Type",
        "Verkada Equivalent",
        "Verkada Resolution",
    ]

    wb = Workbook()
    ws = wb.active
    ws.title = "Equivalents Report"
    ws.append(out_headers)

    no_db_entry = []
    no_verkada_equiv = []
    verkada_links = {}
    row_count = 0

    for (manufacturer, model), count in sorted(cameras.items(), key=lambda x: -x[1]):
        doc = _lookup_camera(coll, manufacturer, model)
        if doc:
            resolution = _resolution_display(doc.get("resolution"))
            form_factor = doc.get("form_factor") or ""
            matched_model = doc.get("model", model)
            environment = doc.get("environment") or ""
            lens_type = doc.get("lens_type") or ""
        else:
            resolution = "NOT FOUND"
            form_factor = "NOT FOUND"
            matched_model = model
            environment = ""
            lens_type = ""
            no_db_entry.append((manufacturer, model))

        verkada_doc = None
        if doc and form_factor and form_factor != "NOT FOUND":
            # Some third-party cameras have no Verkada equivalent; suppress the
            # per-model warning and collect them for a consolidated report.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                verkada_doc = find_verkada_equivalent(
                    verkada_coll,
                    form_factor,
                    doc.get("resolution"),
                    doc.get("environment"),
                    doc.get("lens_type"),
                )

        verkada_model = verkada_doc["model"] if verkada_doc else ""
        verkada_resolution = (
            _resolution_display(verkada_doc.get("resolution")) if verkada_doc else ""
        )
        if verkada_doc:
            verkada_links.setdefault(verkada_model, verkada_doc.get("datasheet") or "")
        if doc and not verkada_doc:
            no_verkada_equiv.append(
                f"{manufacturer} {matched_model} ({resolution}, {form_factor})"
            )

        ws.append(
            [
                manufacturer,
                matched_model,
                count,
                resolution,
                environment,
                form_factor,
                lens_type,
                verkada_model,
                verkada_resolution,
            ]
        )
        row_count += 1

    if no_db_entry:
        print("\nNo database entry found for:")
        for mfr, model in sorted(no_db_entry):
            print(f"  - {mfr} {model}")

    if no_verkada_equiv:
        print("\nNo Verkada equivalent found for:")
        for entry in no_verkada_equiv:
            print(f"  - {entry}")

    if missing_cameras:
        print(f"\nBlank items: {len(missing_cameras)}")
        for entry in missing_cameras:
            file_label = entry["file"] or "(unknown file)"
            print(f"  - {file_label}, row {entry['row']}: {entry['label']}")

    if unmatched_counts:
        print("\nUnmatched items:")
        for value, cnt in sorted(unmatched_counts.items(), key=lambda x: -x[1]):
            print(f'  "{value}": {cnt}')

    if output_path is None:
        output_path = "equivalents_report.xlsx"

    _format_sheet(ws)
    wb.save(output_path)
    print(f"\nWrote {output_path} with {row_count} rows.")

    email_path = _write_email_html(verkada_links, output_path)
    print(f"Wrote {email_path} with {len(verkada_links)} Verkada model(s).")

    if not no_open:
        subprocess.run(["open", output_path])

    return True


def cmd_equivalents(args, coll=None, client=None):
    input_path = Path(args.input_path)

    if input_path.is_file():
        owns_client = client is None
        if owns_client:
            client = MongoClient(MONGO_URI)
            coll = client[MONGO_DB][MONGO_COLL]
        _process_single_report(str(input_path), args.output, args.no_open, coll, client)
        if owns_client:
            client.close()
    elif input_path.is_dir():
        xlsx_files = sorted(input_path.glob("*.xlsx"))
        if not xlsx_files:
            print(f"No .xlsx files found in {input_path}")
            sys.exit(1)

        out_dir = input_path / "EquivalentsReports"
        out_dir.mkdir(exist_ok=True)

        owns_client = client is None
        if owns_client:
            client = MongoClient(MONGO_URI)
            coll = client[MONGO_DB][MONGO_COLL]

        print(f"Processing {len(xlsx_files)} spreadsheet(s) in {input_path}...\n")

        for xlsx_file in xlsx_files:
            output = str(out_dir / xlsx_file.name)
            print(f"--- {xlsx_file.name} ---")
            _process_single_report(str(xlsx_file), output, True, coll, client)
            print()

        if owns_client:
            client.close()

        if not args.no_open:
            subprocess.run(["open", str(out_dir)])
    else:
        print(f"Error: {input_path} is not a file or directory")
        sys.exit(1)
