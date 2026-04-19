#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pymongo",
#   "iterfzf",
# ]
# ///
"""
Script Requirements:
- As a user, I want to provide a CSV file path as a command-line argument to process camera models.
- As a user, I want to interactively select the specific column header containing camera models using fzf.
- As a user, I want to interactively select the specific column header containing quantity counts using fzf.
- As a user, I want to see a preview of the whole CSV file formatted as a readable text table in fzf while selecting columns.
- As a user, I want to interactively select a manufacturer from the database using fzf.
- As a user, I want the script to generate a new CSV named `output.csv` containing aggregated counts and technical specifications (Lens Type, Environment, Form Factor, Resolution).
- As a user, I want fields to remain blank in the output if the specific data point is missing in the database.
"""

import argparse
import csv
import sys
import shlex
import os
from collections import Counter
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


def load_as_lookup(manufacturer: str) -> dict[str, dict]:
    coll = _get_collection()
    lookup = {}
    for doc in coll.find({"manufacturer": manufacturer}, {"_id": False}):
        model = doc.get("model")
        if model:
            lookup[model] = doc
            for alias in doc.get("also_matches", []):
                lookup[alias] = doc
    return lookup


def get_lens_type(is_varifocal):
    if is_varifocal is True:
        return "varifocal"
    elif is_varifocal is False:
        return "fixed"
    return ""


def _parse_resolution(res: str) -> float | None:
    if not res:
        return None
    res = res.strip().upper()
    if res.endswith("MP"):
        try:
            return float(res[:-2])
        except ValueError:
            return None
    if res == "4K":
        return 8.0
    return None


def get_verkada_equivalent(
    resolution: str, environment: str = "", form_factor: str = "", lens_type: str = ""
) -> str:
    res_mp = _parse_resolution(resolution)
    if res_mp is None:
        return ""
    coll = _get_collection()
    for doc in coll.find(
        {"manufacturer": "verkada"}, {"model": 1, "resolution": 1, "_id": False}
    ):
        v_mp = _parse_resolution(doc.get("resolution", ""))
        if v_mp is not None and abs(v_mp - res_mp) < 0.1:
            return doc.get("model", "")
    return ""


def main():
    parser = argparse.ArgumentParser(description="Generate camera tech spec CSV.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = (
        f"{current_opts} --layout=reverse --preview-window=down:80%"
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
import csv, itertools, os
try:
    with open(r'{csv_path}', encoding='utf-8-sig') as f:
        reader = csv.reader(f)

        height = int(os.environ.get('FZF_PREVIEW_LINES', '20'))

        rows = list(itertools.islice(reader, height))

        if rows:
            widths = [max(len(c) for c in col) for col in zip(*rows)]
            for row in rows:
                print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)))

            for _ in range(height - len(rows)):
                print()
except Exception:
    pass
"""

    col_preview_cmd = f"python3 -c {shlex.quote(preview_script)}"

    fzf_kwargs = {
        "preview": col_preview_cmd,
    }

    model_col = iterfzf(
        headers, prompt="Select the column containing Camera Models: ", **fzf_kwargs
    )
    if not model_col:
        print("No column selected. Exiting.")
        sys.exit(1)

    count_col = iterfzf(
        headers, prompt="Select the column containing Counts: ", **fzf_kwargs
    )
    if not count_col:
        print("No count column selected. Exiting.")
        sys.exit(1)

    model_counts = Counter()
    with open(args.input_csv, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            model = row.get(model_col, "").strip()
            raw_count = row.get(count_col, "0").strip()

            try:
                count_val = int(raw_count)
            except ValueError:
                count_val = 0

            if model:
                model_counts[model] += count_val

    # Get manufacturers from MongoDB
    coll = _get_collection()
    manufacturers = sorted(coll.distinct("manufacturer"))

    if not manufacturers:
        print("No manufacturers found in database.")
        sys.exit(1)

    selected_name = iterfzf(
        manufacturers, prompt="Select Manufacturer: ", preview=col_preview_cmd
    )

    if not selected_name:
        print("No manufacturer selected. Exiting.")
        sys.exit(1)

    db = load_as_lookup(selected_name)
    output_rows = []

    for model, count in model_counts.most_common():
        specs = db.get(model, {})

        row = {
            "Model": model,
            "Count": count,
            "Lens Type": get_lens_type(specs.get("varifocal")),
            "Environment": specs.get("environment", ""),
            "Form Factor": specs.get("form_factor", ""),
            "Resolution": specs.get("resolution", ""),
            "Verkada Equivalent": get_verkada_equivalent(
                resolution=specs.get("resolution", ""),
                environment=specs.get("environment", ""),
                form_factor=specs.get("form_factor", ""),
                lens_type=get_lens_type(specs.get("varifocal")),
            ),
        }
        output_rows.append(row)

    output_file = f"{args.input_csv.stem}-output{args.input_csv.suffix}"
    fieldnames = [
        "Model",
        "Count",
        "Lens Type",
        "Environment",
        "Form Factor",
        "Resolution",
        "Verkada Equivalent",
    ]

    with open(output_file, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Successfully wrote {len(output_rows)} rows to {output_file}")


if __name__ == "__main__":
    main()
