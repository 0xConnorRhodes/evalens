#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml", "iterfzf"]
# ///
"""
Sync camdb from a VMS export CSV.

Steps:
  1. Select manufacturer, model, and IP columns via fzf
  2. Deduplicate rows by IP
  3. Download fresh HCL -> working_files/verkada_hcl.csv
  4. Add models missing from YAML database
  5. Update all YAML files from HCL
  6. Generate research sheet next to input CSV
"""

import argparse
import csv
import os
import sys
from pathlib import Path

# Make meta_db importable when run as an inline uv script
sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

from iterfzf import iterfzf

from meta_db.hcl_downloader import download_hcl
from meta_db.hcl_parser import load_hcl_csv
from meta_db.manufacturer_map import load_mappings
from meta_db.model_merger import find_missing_models, add_missing_models
from meta_db.hcl_updater import update_all_from_hcl
from meta_db.research_sheet import deduplicate_by_ip, generate_research_sheet

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
HCL_PATH = PROJECT_ROOT / "working_files" / "verkada_hcl.csv"


def _select_column(headers: list[str], prompt: str, csv_path: Path) -> str | None:
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse"
    return iterfzf(headers, prompt=prompt)


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync camdb from a VMS export CSV.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    input_csv: Path = args.input_csv
    if not input_csv.exists():
        print(f"Error: {input_csv} does not exist.")
        sys.exit(1)

    # --- Step 1: Select columns ---
    with open(input_csv, "r", encoding="utf-8-sig") as f:
        headers = next(csv.reader(f))

    manufacturer_col = _select_column(headers, "Select Manufacturer Column: ", input_csv)
    if not manufacturer_col:
        print("No manufacturer column selected. Exiting.")
        sys.exit(1)

    model_col = _select_column(headers, "Select Model Column: ", input_csv)
    if not model_col:
        print("No model column selected. Exiting.")
        sys.exit(1)

    # Auto-detect IP column
    ip_col = next((h for h in headers if h.lower() == "ip address"), None)
    if ip_col:
        print(f"Auto-detected IP column: {ip_col}")
    else:
        ip_col = _select_column(headers, "Select IP Address Column: ", input_csv)
        if not ip_col:
            print("No IP column selected. Exiting.")
            sys.exit(1)

    # --- Step 2: Read rows and deduplicate by IP ---
    with open(input_csv, "r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    model_counts = deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col)
    print(f"\nFound {len(model_counts)} unique camera models across {sum(model_counts.values())} units")

    # --- Step 3: Download fresh HCL ---
    print(f"\nDownloading HCL to {HCL_PATH}...")
    download_hcl(HCL_PATH)

    # --- Step 4: Add missing models ---
    print("\nChecking for models missing from YAML database...")
    missing = find_missing_models(rows, manufacturer_col, model_col, DATA_DIR)

    if missing:
        total = sum(len(m) for _, m in missing.values())
        print(f"Found {total} missing models:")
        for mfg, (_, models) in missing.items():
            print(f"  {mfg}: {', '.join(models)}")
        add_missing_models(missing, DATA_DIR)
        print("Done adding missing models.")
    else:
        print("No missing models found.")

    # --- Step 5: Update all YAMLs from HCL ---
    print("\nUpdating YAML files from HCL...")
    mappings = load_mappings(DATA_DIR)
    hcl_data = load_hcl_csv(HCL_PATH, mappings)
    matched, total = update_all_from_hcl(hcl_data, DATA_DIR)
    print(f"\nHCL update complete: {matched}/{total} cameras matched ({matched/total*100:.1f}%)" if total else "\nNo cameras processed.")

    # --- Step 6: Generate research sheet ---
    output_path = input_csv.parent / f"{input_csv.stem}-research_sheet{input_csv.suffix}"
    print(f"\nGenerating research sheet -> {output_path}")
    generate_research_sheet(model_counts, DATA_DIR, output_path)
    print("Done.")


if __name__ == "__main__":
    main()
