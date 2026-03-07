#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml", "iterfzf", "openpyxl", "xlsxwriter"]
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
import subprocess
import sys
from pathlib import Path

# Make meta_db importable when run as an inline uv script
sys.path.insert(0, str(Path(__file__).parent.parent / "module"))

from iterfzf import iterfzf

from meta_db.hcl_downloader import download_hcl
from meta_db.hcl_parser import load_hcl_csv
from meta_db.manufacturer_map import load_mappings
from meta_db.model_merger import (
    find_missing_models,
    add_missing_models,
    find_unknown_manufacturers,
    create_manufacturer_file,
    add_alternate_name,
)
from meta_db.hcl_updater import update_all_from_hcl
from meta_db.research_sheet import deduplicate_by_ip, generate_research_sheet

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
HCL_PATH = PROJECT_ROOT / "working_files" / "verkada_hcl.csv"


def read_input_file(path: Path) -> tuple[list[str], list[dict]]:
    """Read headers and rows from a CSV or XLSX file."""
    if path.suffix.lower() == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows_iter = ws.iter_rows(values_only=True)
        headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        rows = [dict(zip(headers, (str(c) if c is not None else "" for c in row))) for row in rows_iter]
        wb.close()
        return headers, rows
    else:
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            rows = list(reader)
        return list(headers), rows


def _select_column(headers: list[str], prompt: str, csv_path: Path) -> str | None:
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse"
    try:
        return iterfzf(headers, prompt=prompt)
    except KeyboardInterrupt:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync camdb from a VMS export CSV.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    input_csv: Path = args.input_csv
    if not input_csv.exists():
        print(f"Error: {input_csv} does not exist.")
        sys.exit(1)

    # --- Step 1: Select columns ---
    headers, rows = read_input_file(input_csv)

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
        ip_col = _select_column(headers, "Select IP Address Column (Esc to skip): ", input_csv)

    # --- Step 1b: Resolve unknown manufacturers ---
    unknown = find_unknown_manufacturers(rows, manufacturer_col, DATA_DIR)
    if unknown:
        existing_stems = sorted(set(load_mappings(DATA_DIR).values()))
        for csv_name, suggested_stem in unknown:
            options = [f"[create new YAML file for {csv_name}]"] + existing_stems
            current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
            os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse"
            try:
                choice = iterfzf(options, prompt=f"Unknown manufacturer '{csv_name}' — create file or map to existing: ")
            except KeyboardInterrupt:
                choice = None
            if choice is None:
                print(f"Skipping '{csv_name}'.")
            elif choice.startswith("[create new YAML file"):
                raw = input(f"YAML stem for '{csv_name}' [{suggested_stem}]: ").strip()
                stem = raw.lower().replace(" ", "_") if raw else suggested_stem
                create_manufacturer_file(csv_name, stem, DATA_DIR)
                print(f"Created data/{stem}.yml and registered '{csv_name}'.")
            else:
                add_alternate_name(csv_name, choice, DATA_DIR)
                print(f"Added '{csv_name}' as alternate name for '{choice}'.")

    # --- Step 2: Deduplicate by IP (or count rows directly) ---
    if ip_col:
        model_counts = deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col)
    else:
        from collections import Counter
        model_counts = dict(
            Counter(
                (row.get(model_col, "").strip(), row.get(manufacturer_col, "").strip())
                for row in rows
                if row.get(model_col, "").strip() and row.get(manufacturer_col, "").strip()
            )
        )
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
    output_path = input_csv.parent / f"{input_csv.stem}-research_sheet.xlsx"
    print(f"\nGenerating research sheet -> {output_path}")
    generate_research_sheet(model_counts, DATA_DIR, output_path)
    print("Done.")
    subprocess.run(["open", str(output_path)])


if __name__ == "__main__":
    main()
