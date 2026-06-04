import json
import re
import subprocess
import sys
from pathlib import Path

from openpyxl import Workbook
from pymongo import MongoClient

from modules.camera_processing import (
    MONGO_COLL,
    MONGO_DB,
    MONGO_URI,
    load_descriptions_config,
    load_manufacturer_config,
    load_spreadsheet,
    match_manufacturer,
    prompt_columns,
    strip_description,
)


def _passes_filter(coll, manufacturer, model, user_filter):
    for pattern in [f"^{re.escape(model)}", re.escape(model)]:
        base = {
            "manufacturer": manufacturer,
            "model": {"$regex": pattern, "$options": "i"},
        }
        if coll.find_one({"$and": [base, user_filter]}):
            return True
    return False


def _extract_row_models(data_rows, mfr_col, model_col):
    config = load_manufacturer_config()
    descriptions = load_descriptions_config()
    result = []
    for row in data_rows:
        if model_col is None:
            raw = str(row[mfr_col] or "").strip()
            if not raw:
                result.append((row, None, None))
                continue
            manufacturer, model = match_manufacturer(raw, config)
            if manufacturer is None:
                result.append((row, None, None))
                continue
            model = strip_description(model, descriptions)
        else:
            raw_mfr = str(row[mfr_col] or "").strip()
            raw_model = str(row[model_col] or "").strip()
            if not raw_mfr or not raw_model:
                result.append((row, None, None))
                continue
            manufacturer, _ = match_manufacturer(raw_mfr, config)
            if manufacturer is None:
                result.append((row, None, None))
                continue
            model = strip_description(raw_model, descriptions)
        result.append((row, manufacturer, model))
    return result


def cmd_filter(args):
    try:
        user_filter = json.loads(args.match)
    except json.JSONDecodeError as e:
        print(f"Error: invalid JSON in --match: {e}")
        sys.exit(1)

    input_files = [Path(f) for f in args.spreadsheets if Path(f).suffix.lower() == ".xlsx"]
    if not input_files:
        print("Error: no .xlsx files found")
        sys.exit(1)

    out_dir = Path(args.out) if args.out else Path("filtered")
    out_dir.mkdir(exist_ok=True)

    client = MongoClient(MONGO_URI)
    coll = client[MONGO_DB][MONGO_COLL]

    total_kept = 0
    total_dropped = 0

    for input_file in input_files:
        rows = load_spreadsheet(str(input_file))
        if not rows:
            print(f"Warning: {input_file.name} is empty, skipping")
            continue

        data_rows = rows[1:]
        if not data_rows:
            print(f"Warning: {input_file.name} has no data rows, skipping")
            continue

        print(f"\n{'=' * 60}")
        print(f"{input_file.name}")
        print(f"{'=' * 60}")
        headers = [str(h or "").strip() for h in rows[0]]
        mfr_col, model_col, _ip_col, _mac_col, _input_mode = prompt_columns(headers, data_rows)

        row_models = _extract_row_models(data_rows, mfr_col, model_col)

        cache = {}
        kept_rows = []
        for row, manufacturer, model in row_models:
            if manufacturer is None or not model:
                total_dropped += 1
                continue
            key = (manufacturer, model)
            if key not in cache:
                cache[key] = _passes_filter(coll, manufacturer, model, user_filter)
            if cache[key]:
                kept_rows.append(row)
                total_kept += 1
            else:
                total_dropped += 1

        out_path = out_dir / input_file.name
        wb = Workbook()
        ws = wb.active
        ws.append(list(rows[0]))
        for row in kept_rows:
            ws.append(list(row))
        wb.save(str(out_path))

        print(f"Kept {len(kept_rows)} / {len(data_rows)} rows → {out_path.name}")

    client.close()

    print(f"\nDone: {total_kept} rows kept, {total_dropped} dropped across {len(input_files)} file(s).")
    print(f"Output: {out_dir}/")

    if not args.no_open:
        subprocess.run(["open", str(out_dir)])
