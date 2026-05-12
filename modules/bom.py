import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from pymongo import MongoClient

from modules.calc_cc import calc_cc_summary
from modules.camera_processing import (
    MONGO_COLL,
    MONGO_DB,
    MONGO_URI,
    extract_cameras,
    load_spreadsheet,
    print_camera_summary,
    prompt_columns,
    prompt_unmatched,
)
from modules.config import load_config
from modules.verkada_matcher import find_verkada_equivalent


def _stream_count(form_factor):
    ff = form_factor.lower()
    if "4 lens" in ff:
        return 4
    if "2 lens" in ff:
        return 2
    return 1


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


def cmd_bom(args, coll=None):
    rows = load_spreadsheet(args.input_file)

    if not rows:
        print("Error: file is empty")
        sys.exit(1)

    headers = [str(h or "").strip() for h in rows[0]]
    data_rows = rows[1:]

    if not data_rows:
        print("Error: file has headers but no data rows")
        sys.exit(1)

    mfr_col, model_col, _ip_col, _mac_col, input_mode = prompt_columns(
        headers, data_rows
    )

    cameras, unmatched, config = extract_cameras(
        data_rows,
        mfr_col,
        model_col,
        count=True,
        filepath=Path(args.input_file).name,
    )

    print_camera_summary(cameras)
    prompt_unmatched(unmatched, cameras)

    rrman_all = False
    rrman_manufacturers = set()
    if args.rrman:
        raw = args.rrman.strip().lower()
        if raw == "all":
            rrman_all = True
        else:
            requested = [m.strip() for m in args.rrman.split(",") if m.strip()]
            valid_keys = {k.lower() for k in config}
            unknown = [m for m in requested if m not in valid_keys]
            if unknown:
                print(f"\nError: unknown manufacturer(s): {', '.join(unknown)}")
                print(f"Valid manufacturers: {', '.join(sorted(valid_keys))}")
                sys.exit(1)
            rrman_manufacturers = set(requested)

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    output_path = args.output
    config = load_config()
    bom_output = config.get("output_files", {}).get("bom", {})
    if rrman_all:
        xlsx_path = "all_verkada_bom.xlsx"
    elif rrman_manufacturers:
        mfr_suffix = "_".join(sorted(rrman_manufacturers))
        xlsx_path = f"hybrid_bom_cc_{mfr_suffix}_rr.xlsx"
    elif bom_output.get("full_cc_bom"):
        xlsx_path = bom_output["full_cc_bom"]
    else:
        xlsx_path = output_path.rsplit(".", 1)[0] + ".xlsx"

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
    no_db_entry = {}
    spec_not_found = {}
    omitted = []

    excluded_ff = set(
        ff.lower()
        for ff in config.get("output_files", {})
        .get("bom", {})
        .get("excluded_form_factors", [])
    )

    for (manufacturer, model), count in sorted(cameras.items(), key=lambda x: -x[1]):
        doc = _lookup_camera(coll, manufacturer, model)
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
        else:
            resolution = "NOT FOUND"
            form_factor = "NOT FOUND"
            matched_model = model
            environment = None
            no_db_entry[(manufacturer, model)] = True

        stream_count = _stream_count(form_factor)
        stream_units = _stream_units(doc.get("resolution") if doc else None)
        if input_mode == "per-stream":
            total_streams = count
        else:
            total_streams = count * stream_count

        if manufacturer.lower() in rrman_manufacturers or rrman_all:
            verkada_doc = find_verkada_equivalent(
                client[MONGO_DB]["verkada"],
                form_factor,
                doc.get("resolution") if doc else None,
                environment,
                doc.get("lens_type") if doc else None,
            )
            if verkada_doc:
                verkada_counts[verkada_doc["model"]] += count
                key = f"{manufacturer} {matched_model}"
                if key not in {m[0] for m in match_log}:
                    match_log.append(
                        (
                            key,
                            verkada_doc["model"],
                            doc.get("datasheet", "") if doc else "",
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
                    count,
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
            ]
        )
        cc_rows.append({"total_streams": total_streams, "stream_units": stream_units})
        cc_count += 1

    if cc_rows:
        cc_summary = calc_cc_summary(cc_rows)
        r = 1
        ws_cc.cell(row=r, column=11, value="CC Bom")
        r += 1
        ws_cc.cell(row=r, column=11, value="Camera Licenses")
        ws_cc.cell(row=r, column=12, value=cc_summary["camera_licenses"])
        r += 1
        for sku, count in cc_summary["cc_counts"].items():
            if count > 0:
                ws_cc.cell(row=r, column=11, value=sku)
                ws_cc.cell(row=r, column=12, value=count)
                r += 1
        ws_cc.cell(row=r, column=11, value="Leftover Stream Units")
        ws_cc.cell(row=r, column=12, value=cc_summary["leftover_stream_units"])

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

    if no_db_entry:
        print("\nNo database entry found for:")
        for mfr, model in sorted(no_db_entry):
            print(f"  - {mfr} {model}")

    if omitted:
        print("\nOmitted from BOM (excluded form factor):")
        for entry in sorted(set(omitted)):
            print(f"  - {entry}")

    wb.save(xlsx_path)

    if owns_client:
        client.close()

    if rrman_all:
        summary = f"\nWrote {xlsx_path} with {len(verkada_counts)} Verkada models."
    else:
        summary = f"\nWrote {xlsx_path} with {cc_count} camera models."
        if rrman_manufacturers:
            summary += f" and {len(verkada_counts)} Verkada models."
    print(summary)

    if not args.no_open:
        subprocess.run(["open", xlsx_path])
