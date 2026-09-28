import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

from modules.calc_cc import calc_cc_summary
from modules.couch import COUCH_COLL, COUCH_DB, VERKADA_COLL, CouchClient
from modules.camera_processing import (
    dedup_per_stream_rows,
    extract_cameras,
    load_spreadsheet,
    print_camera_summary,
    prompt_columns,
    prompt_unmatched,
    resolve_count_method,
)
from modules.config import load_config, set_config_value
from modules.verkada_matcher import find_verkada_equivalent

MISSING_SENTINEL = ("unknown", "(missing model info)")

_HEADER_FONT = Font(size=16, bold=True)
_BODY_FONT = Font(size=16)
# Column width units are relative to the size-11 default font; scale so the
# 16pt body text actually fits (what Excel's double-click auto-fit would do).
_WIDTH_SCALE = 16 / 11


def _channel_count(doc):
    """Channel count from the database doc's channel.count attribute."""
    if not isinstance(doc, dict):
        return None
    channel = doc.get("channel")
    if isinstance(channel, dict):
        count = channel.get("count")
        if isinstance(count, int) and not isinstance(count, bool):
            return count
    return None


def _datasheet_display(doc):
    """Datasheet URL from the doc; first URL when a list is stored."""
    if not isinstance(doc, dict):
        return ""
    datasheet = doc.get("datasheet")
    if isinstance(datasheet, str) and datasheet.strip():
        return datasheet.strip()
    if isinstance(datasheet, list) and datasheet:
        first = str(datasheet[0]).strip()
        return first
    return ""


def _resolution_display(resolution):
    if isinstance(resolution, dict):
        mp = resolution.get("megapixels")
        if mp is not None:
            return int(mp) if mp == int(mp) else mp
    return "NOT FOUND"


def _stream_units(resolution):
    if isinstance(resolution, dict):
        mp = resolution.get("megapixels")
        if mp is not None:
            return 2 if mp > 5 else 1
    return 1


def _lookup_camera(coll, manufacturer, model):
    doc = coll.find_one(
        {
            "manufacturer": manufacturer,
            "model": {"$regex": f"^{re.escape(model)}", "$options": "i"},
        }
    )
    if doc:
        return doc
    doc = coll.find_one(
        {
            "manufacturer": manufacturer,
            "model": {"$regex": re.escape(model), "$options": "i"},
        }
    )
    return doc


def _format_sheet(ws, summary_label_column=None):
    """Apply font sizing/bold header and auto-fit columns to their text."""
    for row in ws.iter_rows():
        for cell in row:
            cell.font = _BODY_FONT
    for cell in ws[1]:
        cell.font = _HEADER_FONT

    # Bold the summary labels (text descriptions beside the counts).
    if summary_label_column is not None:
        for row in ws.iter_rows(
            min_col=summary_label_column, max_col=summary_label_column
        ):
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


def _process_single_bom(
    input_file,
    output_path,
    rrman_arg,
    encoder_arg,
    missing_arg,
    no_open,
    coll,
    client,
    count_method=None,
    count_column=None,
):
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
        data_rows = dedup_per_stream_rows(
            data_rows, name_col, mfr_col, model_col
        )

    missing_cameras = []
    cameras, unmatched, ext_config = extract_cameras(
        data_rows,
        mfr_col,
        model_col,
        count=True,
        filepath=Path(input_file).name,
        missing=missing_cameras,
        count_col=count_col if count_method == "column" else None,
    )

    print_camera_summary(cameras)
    prompt_unmatched(unmatched, cameras)

    has_missing = bool(missing_cameras)
    if has_missing and missing_arg is not None:
        if count_method == "column":
            cameras[MISSING_SENTINEL] = sum(
                entry["count"] for entry in missing_cameras
            )
        else:
            cameras[MISSING_SENTINEL] = len(missing_cameras)

    rrman_all = False
    rrman_manufacturers = set()
    if rrman_arg:
        raw = rrman_arg.strip().lower()
        if raw == "all":
            rrman_all = True
        else:
            requested = [m.strip() for m in rrman_arg.split(",") if m.strip()]
            valid_keys = {k.lower() for k in ext_config}
            unknown = [m for m in requested if m not in valid_keys]
            if unknown:
                print(f"\nError: unknown manufacturer(s): {', '.join(unknown)}")
                print(f"Valid manufacturers: {', '.join(sorted(valid_keys))}")
                return False
            rrman_manufacturers = set(requested)

    config = load_config()
    bom_output = config.get("output_files", {}).get("bom", {})
    excluded_ff = set(
        ff.lower()
        for ff in config.get("output_files", {})
        .get("bom", {})
        .get("excluded_form_factors", [])
    )

    # Look up every item once up front and require channel.count. Stream
    # counts come from that attribute, not from parsing form-factor names.
    doc_cache = {}
    for key in cameras:
        if key == MISSING_SENTINEL:
            continue
        doc_cache[key] = _lookup_camera(coll, key[0], key[1])

    channel_errors = []
    for (manufacturer, model), doc in doc_cache.items():
        if _channel_count(doc) is None:
            if doc is None:
                reason = "not found in database"
            else:
                reason = "missing channel.count"
            channel_errors.append(f"{manufacturer} {model}: {reason}")
    if channel_errors:
        print(
            "\nError: channel count unavailable for the following item(s) "
            "(needed for stream counts):"
        )
        for entry in channel_errors:
            print(f"  - {entry}")
        print(
            "\nRun 'camdb research <spreadsheet>' to add missing cameras and "
            "populate their channel data, then re-run."
        )
        return False

    if output_path:
        xlsx_path = output_path
    elif rrman_all:
        xlsx_path = "all_verkada_bom.xlsx"
    elif rrman_manufacturers:
        mfr_suffix = "_".join(sorted(rrman_manufacturers))
        xlsx_path = f"hybrid_bom_cc_{mfr_suffix}_rr.xlsx"
    elif bom_output.get("full_cc_bom"):
        xlsx_path = bom_output["full_cc_bom"]
    else:
        xlsx_path = "camera_summary.xlsx"

    cc_headers = [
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
    vk_headers = cc_headers[:6] + ["Verkada Equivalent"]

    wb = Workbook()
    if rrman_all:
        ws_vk = wb.active
        ws_vk.title = "Verkada Equivalents"
        ws_vk.append(vk_headers)
    else:
        ws_cc = wb.active
        ws_cc.title = "CC Cameras"
        ws_cc.append(cc_headers)

    cc_count = 0
    cc_rows = []
    rrman_rows = []
    verkada_counts = defaultdict(int)
    unmapped = []
    match_log = []
    spec_not_found = {}
    omitted = []
    has_encoders = False
    encoder_override_model = None

    for (manufacturer, model), count in sorted(cameras.items(), key=lambda x: -x[1]):
        if (manufacturer, model) == MISSING_SENTINEL:
            doc = {"resolution": {"megapixels": missing_arg}}
            resolution = _resolution_display(doc.get("resolution"))
            form_factor = "unknown"
            matched_model = model
            environment = None
        else:
            doc = doc_cache[(manufacturer, model)]
            if doc:
                resolution = _resolution_display(doc.get("resolution"))
                form_factor = doc.get("form_factor") or ""
                matched_model = doc.get("model", model)
                environment = doc.get("environment")
                missing = []
                if resolution == "NOT FOUND":
                    missing.append("resolution")
                if not doc.get("form_factor"):
                    missing.append("form_factor")
                if missing:
                    key = (manufacturer, matched_model)
                    existing = spec_not_found.get(key, [])
                    for s in missing:
                        if s not in existing:
                            existing.append(s)
                    spec_not_found[key] = existing

        is_encoder = "encoder" in form_factor.lower()
        if is_encoder:
            has_encoders = True
            if encoder_arg is not None:
                resolution = _resolution_display({"megapixels": encoder_arg})
                if doc:
                    doc["resolution"] = {"megapixels": encoder_arg}
            if (rrman_all or manufacturer.lower() in rrman_manufacturers) and encoder_override_model is None:
                default_model = config.get("output_files", {}).get("bom", {}).get("default_encoder_model", "")
                if default_model:
                    encoder_override_model = default_model
                    print(f"\nUsing encoder model from config: {encoder_override_model}")
                else:
                    encoder_override_model = input(
                        "\nEncoder devices detected. Enter Verkada model name for encoder equivalents: "
                    ).strip()
                    if encoder_override_model:
                        set_config_value("output_files.bom", "default_encoder_model", encoder_override_model)

        if (manufacturer, model) == MISSING_SENTINEL:
            # A row with no model info is a single physical camera by
            # definition; there is no database doc to carry channel.count.
            stream_count = 1
        else:
            stream_count = doc["channel"]["count"]
        stream_units = _stream_units(doc.get("resolution") if doc else None)
        if input_mode == "per-stream":
            total_streams = count
            physical_count = (
                (count + stream_count - 1) // stream_count
                if stream_count > 1
                else count
            )
        else:
            total_streams = count * stream_count
            physical_count = count

        if manufacturer.lower() in rrman_manufacturers or rrman_all:
            if is_encoder and encoder_override_model:
                verkada_doc = {"model": encoder_override_model}
            else:
                verkada_doc = find_verkada_equivalent(
                    client[COUCH_DB][VERKADA_COLL],
                    form_factor,
                    doc.get("resolution") if doc else None,
                    environment,
                    doc.get("lens_type") if doc else None,
                )
            if verkada_doc:
                verkada_counts[verkada_doc["model"]] += physical_count
                key = f"{manufacturer} {matched_model}"
                if key not in {m[0] for m in match_log}:
                    match_log.append(
                        (
                            key,
                            verkada_doc["model"],
                            _datasheet_display(doc),
                        )
                    )
            else:
                unmapped.append(
                    f"{manufacturer} {matched_model} ({resolution}, {form_factor})"
                )
            verkada_model = verkada_doc["model"] if verkada_doc else ""
            rrman_rows.append(
                [
                    manufacturer,
                    matched_model,
                    physical_count,
                    resolution,
                    environment or "",
                    form_factor,
                    verkada_model,
                ]
            )
            continue

        if form_factor.lower() in excluded_ff:
            omitted.append(f"{manufacturer} {matched_model}")
            continue

        datasheet = _datasheet_display(doc)
        ws_cc.append(
            [
                manufacturer,
                matched_model,
                count,
                resolution,
                environment or "",
                form_factor,
                stream_count,
                stream_units,
                total_streams,
                datasheet,
            ]
        )
        if datasheet:
            ws_cc.cell(row=ws_cc.max_row, column=10).hyperlink = datasheet
        cc_rows.append({"total_streams": total_streams, "stream_units": stream_units})
        cc_count += 1

    if cc_rows:
        cc_summary = calc_cc_summary(cc_rows)
        r = 1
        ws_cc.cell(row=r, column=12, value="CC Bom")
        r += 1
        ws_cc.cell(row=r, column=12, value="Camera Licenses")
        ws_cc.cell(row=r, column=13, value=cc_summary["camera_licenses"])
        r += 1
        for sku, count in cc_summary["cc_counts"].items():
            if count > 0:
                ws_cc.cell(row=r, column=12, value=sku)
                ws_cc.cell(row=r, column=13, value=count)
                r += 1
        ws_cc.cell(row=r, column=12, value="Leftover Stream Units")
        ws_cc.cell(row=r, column=13, value=cc_summary["leftover_stream_units"])

    if rrman_manufacturers or rrman_all:
        if rrman_all:
            ws_vk = wb.active
            for row in rrman_rows:
                ws_vk.append(row)
        else:
            ws_vk = wb.create_sheet("Verkada Equivalents")
            ws_vk.append(vk_headers)
            for row in rrman_rows:
                ws_vk.append(row)
        ws_vk.cell(row=1, column=9, value="Verkada Model")
        ws_vk.cell(row=1, column=10, value="Count")
        r = 2
        for vk_model, vk_count in sorted(verkada_counts.items(), key=lambda x: -x[1]):
            ws_vk.cell(row=r, column=9, value=vk_model)
            ws_vk.cell(row=r, column=10, value=vk_count)
            r += 1

    if unmapped:
        print("\nWarning: could not map the following to Verkada equivalents:")
        for entry in unmapped:
            print(f"  - {entry}")

    if spec_not_found:
        print(
            "\nSpecs not found (item exists in database but is missing specifications):"
        )
        for (mfr, model), missing in sorted(spec_not_found.items()):
            specs = ", ".join(missing)
            print(f"  - {mfr} {model}: missing {specs}")

    if omitted:
        print("\nOmitted from BOM (excluded form factor):")
        for entry in sorted(set(omitted)):
            print(f"  - {entry}")

    if has_encoders and encoder_arg is None:
        print(
            "\nWarning: encoder devices detected but --encoder was not specified. "
            "Encoder resolutions will use database values. "
            "Use --encoder <megapixels> to override."
        )

    if has_missing:
        if missing_arg is None:
            print(
                f"\nWarning: {len(missing_cameras)} camera(s) with missing model info "
                "were skipped. Use --missing <megapixels> to include them with an "
                "assumed resolution."
            )
            print("Skipped rows:")
            for entry in missing_cameras:
                file_label = entry["file"] or "(unknown file)"
                print(
                    f"  - {file_label}, row {entry['row']}: {entry['label']}"
                )
        else:
            print(
                f"\nAssumed {len(missing_cameras)} camera(s) with missing model info "
                f"at {missing_arg} MP (per --missing)."
            )
            for entry in missing_cameras:
                file_label = entry["file"] or "(unknown file)"
                print(
                    f"  - {file_label}, row {entry['row']}: {entry['label']}"
                )

    for sheet in wb.worksheets:
        if sheet.title == "CC Cameras":
            _format_sheet(sheet, summary_label_column=12)
        else:
            _format_sheet(sheet)

    wb.save(xlsx_path)

    if rrman_all:
        summary = f"\nWrote {xlsx_path} with {len(verkada_counts)} Verkada models."
    else:
        summary = f"\nWrote {xlsx_path} with {cc_count} camera models."
        if rrman_manufacturers:
            summary += f" and {len(verkada_counts)} Verkada models."
    print(summary)

    if not no_open:
        subprocess.run(["open", xlsx_path])

    return True


def cmd_bom(args, coll=None, client=None):
    input_path = Path(args.input_path)

    if input_path.is_file():
        output = args.output
        owns_client = client is None
        if owns_client:
            client = CouchClient()
            coll = client[COUCH_DB][COUCH_COLL]
        _process_single_bom(
            str(input_path),
            output,
            args.rrman,
            args.encoder,
            args.missing,
            args.no_open,
            coll,
            client,
            count_method=args.count_method,
            count_column=args.count_column,
        )
        if owns_client:
            client.close()
    elif input_path.is_dir():
        xlsx_files = sorted(input_path.glob("*.xlsx"))
        if not xlsx_files:
            print(f"No .xlsx files found in {input_path}")
            sys.exit(1)

        bom_dir = input_path / "BOM"
        bom_dir.mkdir(exist_ok=True)

        owns_client = client is None
        if owns_client:
            client = CouchClient()
            coll = client[COUCH_DB][COUCH_COLL]

        print(f"Processing {len(xlsx_files)} spreadsheet(s) in {input_path}...\n")

        for xlsx_file in xlsx_files:
            output = str(bom_dir / xlsx_file.name)
            print(f"--- {xlsx_file.name} ---")
            _process_single_bom(
                str(xlsx_file),
                output,
                args.rrman,
                args.encoder,
                args.missing,
                True,
                coll,
                client,
                count_method=args.count_method,
                count_column=args.count_column,
            )
            print()

        if owns_client:
            client.close()

        if not args.no_open:
            subprocess.run(["open", str(bom_dir)])
    else:
        print(f"Error: {input_path} is not a file or directory")
        sys.exit(1)
