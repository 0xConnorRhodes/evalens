import sys
from pathlib import Path

from modules import couch
from modules.camera_processing import (
    extract_cameras,
    filter_by_manufacturer,
    load_spreadsheet,
    print_camera_summary,
    prompt_columns,
    prompt_unmatched,
    write_cameras_to_db,
)


def clear_research_status(db, dry_run=False):
    cameras = db.find(status="research")
    if not cameras:
        print("No cameras tagged for research.")
        return

    for cam in cameras:
        print(f"  {cam['manufacturer']} {cam['model']} (to_research: {cam.get('to_research', [])})")

    if dry_run:
        print(f"\n[DRY RUN] Would clear research status from {len(cameras)} camera(s)")
        return

    for cam in cameras:
        cam.pop("status", None)
        cam.pop("to_research", None)
        db.save(cam)
    print(f"\nCleared research status from {len(cameras)} camera(s)")


def cmd_research(args, db=None):
    if getattr(args, "clear", False):
        if db is None:
            db = couch.third_party()

        clear_research_status(db, dry_run=getattr(args, "dry_run", False))
        return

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

    if db is None:
        db = couch.third_party()

    specs = [s.strip() for s in args.spec.split(",") if s.strip()]
    dry_run = getattr(args, "dry_run", False)

    write_cameras_to_db(all_cameras, specs, db, dry_run)
