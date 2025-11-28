#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
#   "iterfzf",
# ]
# ///
"""
Script Requirements:
- As a user, I want to provide a CSV file path as a command-line argument to process camera models.
- As a user, I want to interactively select the specific column header containing camera models using fzf.
- As a user, I want to interactively select the specific column header containing quantity counts using fzf.
- As a user, I want to see a preview of the whole CSV file formatted as a readable text table in fzf while selecting columns.
- As a user, I want to interactively select a manufacturer (YAML data source) from `$HOME/code/camdb/data` using fzf, with a file preview.
- As a user, I want the script to generate a new CSV named `output.csv` containing aggregated counts and technical specifications (Lens Type, Environment, Form Factor, Resolution).
- As a user, I want fields to remain blank in the output if the specific data point is missing in the YAML source.
"""

import argparse
import csv
import sys
import shlex
import os
from collections import Counter
from pathlib import Path

import yaml
from iterfzf import iterfzf

from src.calculate_verkada_equivalents import get_verkada_equivalent

def load_yaml_db(file_path: Path) -> dict:
    """Loads YAML and creates a lookup dict by model name, including matches."""
    if not file_path.exists():
        print(f"Error: Database file {file_path} not found.")
        sys.exit(1)

    with open(file_path, "r") as f:
        data = yaml.safe_load(f)

    lookup = {}
    if not data:
        return lookup

    for entry in data:
        model = entry.get("model")
        if model:
            lookup[model] = entry
            # Handle aliases
            for alias in entry.get("also_matches", []):
                lookup[alias] = entry
    return lookup

def get_lens_type(is_varifocal):
    """Converts boolean varifocal to string description."""
    if is_varifocal is True:
        return "varifocal"
    elif is_varifocal is False:
        return "fixed"
    return ""

def main():
    parser = argparse.ArgumentParser(description="Generate camera tech spec CSV.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    # Configure FZF environment:
    # --layout=reverse: Puts the prompt/input at the top of the screen
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=down:80%"

    # 1. Read Headers and Prompt for Model Column
    try:
        with open(args.input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            headers = next(reader)
    except StopIteration:
        print("Error: CSV file is empty.")
        sys.exit(1)

    # Prepare Preview Command for CSV Columns
    csv_path = args.input_csv.resolve()

    # Python script to format CSV as a table for the preview
    # We use python inside the preview to ensure it works cross-platform without 'column' utility dependencies
    preview_script = f"""
import csv, itertools, os
try:
    with open(r'{csv_path}', encoding='utf-8-sig') as f:
        reader = csv.reader(f)

        # Get preview height from fzf env var, default to 20 if missing
        height = int(os.environ.get('FZF_PREVIEW_LINES', '20'))

        # Read only as many rows as can fit
        rows = list(itertools.islice(reader, height))

        if rows:
            # Calculate max width for each column
            widths = [max(len(c) for c in col) for col in zip(*rows)]
            # Print rows formatted
            for row in rows:
                print("  ".join(cell.ljust(width) for cell, width in zip(row, widths)))

            # Pad out remaining lines with blanks to ensure window is filled
            for _ in range(height - len(rows)):
                print()
except Exception:
    pass
"""

    col_preview_cmd = f"python3 -c {shlex.quote(preview_script)}"

    fzf_kwargs = {
        "preview": col_preview_cmd,
    }

    model_col = iterfzf(headers, prompt="Select the column containing Camera Models: ", **fzf_kwargs)
    if not model_col:
        print("No column selected. Exiting.")
        sys.exit(1)

    count_col = iterfzf(headers, prompt="Select the column containing Counts: ", **fzf_kwargs)
    if not count_col:
        print("No count column selected. Exiting.")
        sys.exit(1)

    # 2. Parse CSV and Count Models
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

    # 3. Prompt for Manufacturer (YAML Source)
    data_dir = Path.home() / "code" / "camdb" / "data"

    if not data_dir.exists():
        print(f"Error: Directory '{data_dir}' not found.")
        sys.exit(1)

    yaml_files = [
        f for f in data_dir.iterdir()
        if f.is_file() and f.suffix == ".yml" and "meta" not in f.parts
    ]

    if not yaml_files:
        print(f"No YAML files found in {data_dir}.")
        sys.exit(1)

    file_choices = {f.stem: f for f in yaml_files}

    # Use col_preview_cmd to show the CSV table instead of the YAML file
    selected_name = iterfzf(
        list(file_choices.keys()),
        prompt="Select Manufacturer: ",
        preview=col_preview_cmd
    )

    if not selected_name:
        print("No manufacturer selected. Exiting.")
        sys.exit(1)

    selected_file = file_choices[selected_name]

    # 4. Load Data and Process
    db = load_yaml_db(selected_file)
    output_rows = []

    # Sort by count descending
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
                lens_type=get_lens_type(specs.get("varifocal"))
            ),
        }
        output_rows.append(row)

    # 5. Write Output
    output_file = f"{args.input_csv.stem}-output{args.input_csv.suffix}"
    fieldnames = ["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent"]

    with open(output_file, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Successfully wrote {len(output_rows)} rows to {output_file}")

if __name__ == "__main__":
    main()
