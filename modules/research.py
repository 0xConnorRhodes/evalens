import sys
from pathlib import Path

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
    all_cameras = {}
    all_unmatched = []
    config = None
    processed_any = False

    for i, path in enumerate(args.spreadsheets):
        print(f"\n{'=' * 60}")
        print(f"Processing [{i + 1}/{len(args.spreadsheets)}]: {path}")
        print(f"{'=' * 60}")

        rows = load_spreadsheet(path)

        if not rows:
            print("Error: spreadsheet is empty, skipping")
            continue

        processed_any = True
        headers = [str(h or "").strip() for h in rows[0]]
        data_rows = rows[1:]

        mfr_col, model_col, _, _, _ = prompt_columns(headers, data_rows)

        cameras, unmatched, config = extract_cameras(
            data_rows, mfr_col, model_col, filepath=Path(path).name
        )
        all_cameras.update(cameras)
        all_unmatched.extend(unmatched)

    if not processed_any:
        print("Error: all spreadsheets are empty")
        sys.exit(1)

    if not all_cameras and not all_unmatched:
        return

    print(f"\n{'=' * 60}")
    print(f"Combined results from {len(args.spreadsheets)} file(s)")
    print(f"{'=' * 60}")

    print_camera_summary(all_cameras)
    prompt_unmatched(all_unmatched, all_cameras)

    manufacturer_filter = getattr(args, "manufacturer", None)
    all_cameras = filter_by_manufacturer(all_cameras, manufacturer_filter, config)

    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    specs = [s.strip() for s in args.spec.split(",") if s.strip()]
    dry_run = getattr(args, "dry_run", False)

    write_cameras_to_db(all_cameras, specs, coll, dry_run)

    if owns_client:
        client.close()
