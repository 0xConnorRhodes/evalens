import re
import subprocess
import sys
from collections import defaultdict

from openpyxl import Workbook
from pymongo import MongoClient

from modules.calc_cc import calc_cc_summary
from modules.camera_processing import (
    MONGO_COLL,
    MONGO_DB,
    MONGO_URI,
    extract_cameras,
    filter_by_manufacturer,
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


BOM_TYPES = {
    1: "Full Command Connector",
    2: "Partial CC / Partial Equivalents",
    3: "Verkada Equivalents",
}


def _prompt_bom_type():
    print("\nSelect BOM type:")
    for num, label in BOM_TYPES.items():
        print(f"  {num}. {label}")
    while True:
        choice = input("\nEnter number: ").strip()
        try:
            choice = int(choice)
            if choice in BOM_TYPES:
                return choice
        except ValueError:
            pass
        print(f"Invalid choice. Enter a number 1-{len(BOM_TYPES)}.")


def _fzf_select_manufacturers(manufacturers):
    input_text = "\n".join(sorted(manufacturers))
    result = subprocess.run(
        [
            "fzf",
            "--multi",
            "--prompt",
            "Select manufacturers to replace (TAB to multi-select): ",
        ],
        input=input_text,
        capture_output=True,
        text=True,
    )
    if result.returncode == 130:
        print("\nCancelled.")
        sys.exit(0)
    if result.returncode != 0 or not result.stdout.strip():
        print("\nNo manufacturers selected.")
        sys.exit(0)
    return set(result.stdout.strip().splitlines())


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

    bom_type = _prompt_bom_type()
    if bom_type == 3:
        print(f"\n{BOM_TYPES[bom_type]} is not yet implemented.")
        return

    cameras, unmatched, config = extract_cameras(
        data_rows, mfr_col, model_col, count=True
    )

    print_camera_summary(cameras)
    prompt_unmatched(unmatched, cameras)

    manufacturer_filter = getattr(args, "manufacturer", None)
    cameras = filter_by_manufacturer(cameras, manufacturer_filter, config)

    excluded_manufacturers = set()
    if bom_type == 2:
        all_manufacturers = {mfr for mfr, _ in cameras}
        excluded_manufacturers = _fzf_select_manufacturers(all_manufacturers)

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    output_path = args.output
    config = load_config()
    bom_output = config.get("output_files", {}).get("bom", {})
    if bom_type == 1 and bom_output.get("full_cc_bom"):
        xlsx_path = bom_output["full_cc_bom"]
    else:
        xlsx_path = output_path.rsplit(".", 1)[0] + ".xlsx"

    wb = Workbook()
    ws_cc = wb.active
    ws_cc.title = "CC Cameras"

    cc_headers = [
        "Manufacturer",
        "Model",
        "Count",
        "Resolution",
        "Form Factor",
        "Stream Count",
        "Stream Units",
        "Total Streams",
    ]
    ws_cc.append(cc_headers)

    cc_count = 0
    cc_rows = []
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

        if bom_type == 2 and manufacturer in excluded_manufacturers:
            verkada_doc = find_verkada_equivalent(
                client[MONGO_DB]["verkada"],
                form_factor,
                doc.get("resolution") if doc else None,
                environment,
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
            continue

        if form_factor.lower() in excluded_ff:
            omitted.append(f"{manufacturer} {matched_model}")
            continue

        stream_count = _stream_count(form_factor)
        stream_units = _stream_units(doc.get("resolution") if doc else None)
        if input_mode == "per-stream":
            total_streams = count
        else:
            total_streams = count * stream_count
        ws_cc.append(
            [
                manufacturer,
                matched_model,
                count,
                resolution,
                form_factor,
                stream_count,
                stream_units,
                total_streams,
            ]
        )
        cc_rows.append({"total_streams": total_streams, "stream_units": stream_units})
        cc_count += 1

    if cc_rows:
        ws_cc.append([])
        cc_summary = calc_cc_summary(cc_rows)
        ws_cc.append(["CC Bom"])
        ws_cc.append(["Camera Licenses", cc_summary["camera_licenses"]])
        for sku, count in cc_summary["cc_counts"].items():
            if count > 0:
                ws_cc.append([sku, count])
        ws_cc.append(["Leftover Stream Units", cc_summary["leftover_stream_units"]])

    if bom_type == 2:
        ws_vk = wb.create_sheet("Verkada Equivalents")
        vk_headers = ["Verkada Model", "Count"]
        ws_vk.append(vk_headers)
        for vk_model, vk_count in sorted(verkada_counts.items(), key=lambda x: -x[1]):
            ws_vk.append([vk_model, vk_count])

    if unmapped:
        print("\nWarning: could not map the following to Verkada equivalents:")
        for entry in unmapped:
            print(f"  - {entry}")

    if match_log:
        print("\nVerkada Equivalent Mapping:")
        for src, vk, ds in match_log:
            print(f"\n  model: {src}")
            print(f"  equivalent: {vk}")
            print(f"  link: {ds}")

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

    summary = f"\nWrote {xlsx_path} with {cc_count} camera models."
    if bom_type == 2:
        summary += f" and {len(verkada_counts)} Verkada models."
    print(summary)
