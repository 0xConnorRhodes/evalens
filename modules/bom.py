import csv
import re
import sys

from pymongo import MongoClient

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


def _stream_count(form_factor):
    ff = form_factor.lower()
    if "4 lens" in ff:
        return 4
    if "2 lens" in ff:
        return 2
    return 1


def _stream_units(resolution):
    match = re.match(r"([\d.]+)", str(resolution))
    if match:
        mp = float(match.group(1))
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

    mfr_col, model_col = prompt_columns(headers, data_rows)

    cameras, unmatched, config = extract_cameras(
        data_rows, mfr_col, model_col, count=True
    )

    print_camera_summary(cameras)
    prompt_unmatched(unmatched, cameras)

    manufacturer_filter = getattr(args, "manufacturer", None)
    cameras = filter_by_manufacturer(cameras, manufacturer_filter, config)

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    output_path = args.output

    with open(output_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Manufacturer",
                "Model",
                "Count",
                "Resolution",
                "Form Factor",
                "Stream Count",
                "Stream Units",
            ]
        )
        for (manufacturer, model), count in sorted(
            cameras.items(), key=lambda x: -x[1]
        ):
            doc = _lookup_camera(coll, manufacturer, model)
            if doc:
                resolution = re.sub(r"MP$", "", str(doc.get("resolution", "")))
                form_factor = doc.get("form_factor", "")
                matched_model = doc.get("model", model)
            else:
                resolution = "NOT FOUND"
                form_factor = "NOT FOUND"
                matched_model = model
            writer.writerow(
                [
                    manufacturer,
                    matched_model,
                    count,
                    resolution,
                    form_factor,
                    _stream_count(form_factor),
                    _stream_units(doc.get("resolution", "") if doc else ""),
                ]
            )

    if owns_client:
        client.close()

    print(f"\nWrote {output_path} with {len(cameras)} unique camera models.")
