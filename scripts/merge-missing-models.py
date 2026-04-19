#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pymongo",
#   "iterfzf",
# ]
# ///
"""
Merge Missing Models

Script to find camera models in a CSV that aren't in the database
and add them with minimal data (manufacturer and model). After adding models,
optionally runs update-camdb-from-verkada-hcl.py to populate HCL data.
"""

import argparse
import csv
import sys
import os
import subprocess
from pathlib import Path

from iterfzf import iterfzf
from pymongo import MongoClient

MONGO_URI = "***REMOVED***"

_client = None


def _get_collection():
    global _client
    if _client is None:
        _client = MongoClient(MONGO_URI)
    return _client["camdb"]["cameras"]


def load_model_set(manufacturer: str) -> set[str]:
    coll = _get_collection()
    models = set()
    for doc in coll.find(
        {"manufacturer": manufacturer}, {"model": 1, "also_matches": 1}
    ):
        if doc.get("model"):
            models.add(doc["model"])
            for alias in doc.get("also_matches", []):
                models.add(alias)
    return models


def load_entries(manufacturer: str) -> list[dict]:
    coll = _get_collection()
    return list(coll.find({"manufacturer": manufacturer}, {"_id": False}))


def save_entries(manufacturer: str, entries: list[dict]) -> None:
    coll = _get_collection()
    coll.delete_many({"manufacturer": manufacturer})
    if entries:
        docs = [{k: v for k, v in e.items() if k != "_id"} for e in entries]
        coll.insert_many(docs)


def create_camera_entry(manufacturer: str, model: str) -> dict:
    return {"manufacturer": manufacturer, "model": model}


def main():
    parser = argparse.ArgumentParser(
        description="Find camera models in CSV that aren't in the database and add them."
    )
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing to database",
    )
    parser.add_argument(
        "--no-update-hcl",
        action="store_true",
        help="Skip calling update-camdb-from-verkada-hcl.py after adding models",
    )
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = (
        f"{current_opts} --layout=reverse --preview-window=right:40%"
    )

    try:
        with open(args.input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            headers = next(reader)
    except StopIteration:
        print("Error: CSV file is empty.")
        sys.exit(1)

    csv_path = args.input_csv.resolve()
    preview_script = f"""
import csv, sys, itertools, os
try:
    column_name = sys.argv[1] if len(sys.argv) > 1 else ""
    if not column_name:
        print("Select a column to preview data")
        sys.exit(0)

    with open(r'{csv_path}', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        height = int(os.environ.get('FZF_PREVIEW_LINES', '20'))

        print(f"Data from column: {{column_name}}")
        print("-" * 40)

        for i, row in enumerate(itertools.islice(reader, height)):
            value = row.get(column_name, "")
            print(f"{{i+1:3d}}: {{value}}")

except Exception as e:
    print(f"Error: {{e}}")
"""

    import shlex

    col_preview_cmd = f"python3 -c {shlex.quote(preview_script)} {{}}"
    fzf_kwargs = {"preview": col_preview_cmd}

    manufacturer_col = iterfzf(
        headers, prompt="Select Manufacturer Column: ", **fzf_kwargs
    )
    if not manufacturer_col:
        print("No manufacturer column selected. Exiting.")
        sys.exit(1)

    model_col = iterfzf(headers, prompt="Select Model Column: ", **fzf_kwargs)
    if not model_col:
        print("No model column selected. Exiting.")
        sys.exit(1)

    with open(args.input_csv, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    manufacturers = set()
    for row in rows:
        manufacturer = row.get(manufacturer_col, "").strip()
        if manufacturer:
            manufacturers.add(manufacturer)

    # Get known manufacturers from MongoDB
    coll = _get_collection()
    known_manufacturers = {m.lower() for m in coll.distinct("manufacturer")}

    manufacturer_to_key = {}
    for manufacturer in manufacturers:
        if manufacturer.lower() in known_manufacturers:
            manufacturer_to_key[manufacturer] = manufacturer.lower()

    all_missing = {}
    manufacturers_to_update = {}

    for manufacturer in sorted(manufacturers):
        manufacturer_key = manufacturer_to_key.get(manufacturer)
        if not manufacturer_key:
            print(f"Warning: Unknown manufacturer '{manufacturer}', skipping...")
            continue

        db_models = load_model_set(manufacturer_key)

        csv_models = set()
        for row in rows:
            if row.get(manufacturer_col, "").strip() == manufacturer:
                model = row.get(model_col, "").strip()
                if model:
                    csv_models.add(model)

        missing = csv_models - db_models
        if missing:
            all_missing[manufacturer] = sorted(missing)
            manufacturers_to_update[manufacturer] = (manufacturer_key, sorted(missing))

    if all_missing:
        total_missing = sum(len(models) for models in all_missing.values())
        print(f"\nFound {total_missing} missing models:\n")

        for manufacturer, models in all_missing.items():
            print(f"{manufacturer} ({len(models)} models):")
            for model in models:
                print(f"  - {model}")
            print()

        if args.dry_run:
            print("DRY RUN: Would add the above models to the database.")
            print("Run again without --dry-run to make changes.")
            return

        print("Adding missing models to database...")
        for manufacturer, (manufacturer_key, models) in manufacturers_to_update.items():
            print(f"  Adding {len(models)} new models for {manufacturer}...")

            existing_data = load_entries(manufacturer_key)

            proper_manufacturer_name = manufacturer
            if existing_data:
                proper_manufacturer_name = existing_data[0].get(
                    "manufacturer", manufacturer_key
                )

            for model in models:
                new_entry = create_camera_entry(proper_manufacturer_name, model)
                existing_data.append(new_entry)

            save_entries(manufacturer_key, existing_data)
            print(f"    Added {len(models)} models for {manufacturer}")

        print("\nMissing models added successfully.")

        if not args.no_update_hcl:
            hcl_csv = Path(__file__).parent.parent / "testfiles" / "verkada_hcl.csv"
            if not hcl_csv.exists():
                print("\nSkipping HCL update: HCL CSV file not found at:")
                print(f"  {hcl_csv}")
            else:
                print("\nUpdating HCL data for newly added models...")
                update_script = (
                    Path(__file__).parent / "update-camdb-from-verkada-hcl.py"
                )
                try:
                    result = subprocess.run(
                        ["uv", "run", str(update_script)],
                        capture_output=True,
                        text=True,
                        cwd=Path(__file__).parent.parent,
                    )
                    print(result.stdout)
                    if result.returncode != 0:
                        print(f"Warning: HCL update script returned non-zero exit code")
                except Exception as e:
                    print(f"Warning: Failed to run HCL update script: {e}")
        else:
            print("\nSkipping HCL update (--no-update-hcl flag was set).")
    else:
        print("\nNo missing models found. All CSV models are in the database.")


if __name__ == "__main__":
    main()
