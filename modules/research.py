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
    write_cameras_to_db,
)


def cmd_research(args, coll=None):
    rows = load_spreadsheet(args.spreadsheet)

    if not rows:
        print("Error: spreadsheet is empty")
        sys.exit(1)

    headers = [str(h or "").strip() for h in rows[0]]
    data_rows = rows[1:]

    mfr_col, model_col, _, _, _ = prompt_columns(headers, data_rows)

    cameras, unmatched, config = extract_cameras(data_rows, mfr_col, model_col)

    print_camera_summary(cameras)
    prompt_unmatched(unmatched, cameras)

    manufacturer_filter = getattr(args, "manufacturer", None)
    cameras = filter_by_manufacturer(cameras, manufacturer_filter, config)

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    specs = [s.strip() for s in args.spec.split(",") if s.strip()]
    dry_run = getattr(args, "dry_run", False)

    write_cameras_to_db(cameras, specs, coll, dry_run)

    if owns_client:
        client.close()
