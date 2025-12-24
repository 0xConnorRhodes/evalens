# /// script
#!/usr/bin/env -S uv run --script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
#   "iterfzf",
# ]
# ///
"""
Merge Missing Models

Script to find camera models in a CSV that aren't in the manufacturer's yml file.
Phase 1: Find and print missing models.
Future phases will add functionality to merge missing models into yaml files.
"""

import argparse
import csv
import sys
import shlex
import os
from pathlib import Path

import yaml
from iterfzf import iterfzf


def load_yaml_models(yaml_file: Path) -> set:
    """
    Load all model names from a YAML file into a set.

    Args:
        yaml_file: Path to the YAML file

    Returns:
        Set of model names (including also_matches aliases)
    """
    if not yaml_file.exists():
        print(f"Warning: YAML file {yaml_file} not found.")
        return set()

    with open(yaml_file, "r") as f:
        data = yaml.safe_load(f)

    models = set()
    if data:
        for entry in data:
            model = entry.get("model")
            if model:
                models.add(model)
                # Also include aliases
                for alias in entry.get("also_matches", []):
                    models.add(alias)

    return models


def main():
    parser = argparse.ArgumentParser(description="Find camera models in CSV that aren't in the manufacturer's yml file.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    # Configure FZF environment
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=right:40%"

    # Read CSV headers
    try:
        with open(args.input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            headers = next(reader)
    except StopIteration:
        print("Error: CSV file is empty.")
        sys.exit(1)

    # Prepare Preview Command for Selected Column Data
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

    col_preview_cmd = f"python3 -c {shlex.quote(preview_script)} {{}}"
    fzf_kwargs = {"preview": col_preview_cmd}

    # Select Manufacturer column
    manufacturer_col = iterfzf(headers, prompt="Select Manufacturer Column: ", **fzf_kwargs)
    if not manufacturer_col:
        print("No manufacturer column selected. Exiting.")
        sys.exit(1)

    # Select Model column
    model_col = iterfzf(headers, prompt="Select Model Column: ", **fzf_kwargs)
    if not model_col:
        print("No model column selected. Exiting.")
        sys.exit(1)

    # Read CSV and extract unique manufacturers and models
    with open(args.input_csv, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    # Get all unique manufacturer values from the CSV
    manufacturers = set()
    for row in rows:
        manufacturer = row.get(manufacturer_col, "").strip()
        if manufacturer:
            manufacturers.add(manufacturer)

    # Map manufacturer names to yaml files
    data_dir = Path(__file__).parent.parent / "data"
    manufacturer_to_yaml = {
        "bosch": "bosch",
        "axis": "axis",
        "hanwha": "hanwha",
        "panasonic": "panasonic",
        "sony": "sony",
        "vivotek": "vivotek",
        "verkada": "verkada",
        # Handle common variations
        "Bosch": "bosch",
        "Axis": "axis",
        "Hanwha": "hanwha",
        "Panasonic": "panasonic",
        "Sony": "sony",
        "VIVOTEK": "vivotek",
        "i-PRO": "panasonic",
    }

    # Find missing models for each manufacturer
    all_missing = {}
    for manufacturer in sorted(manufacturers):
        yaml_name = manufacturer_to_yaml.get(manufacturer)
        if not yaml_name:
            # Try lowercase
            yaml_name = manufacturer_to_yaml.get(manufacturer.lower())
            if not yaml_name:
                print(f"Warning: Unknown manufacturer '{manufacturer}', skipping...")
                continue

        yaml_file = data_dir / f"{yaml_name}.yml"
        yaml_models = load_yaml_models(yaml_file)

        # Get models from CSV for this manufacturer
        csv_models = set()
        for row in rows:
            if row.get(manufacturer_col, "").strip() == manufacturer:
                model = row.get(model_col, "").strip()
                if model:
                    csv_models.add(model)

        # Find missing models
        missing = csv_models - yaml_models
        if missing:
            all_missing[manufacturer] = sorted(missing)

    # Print results
    if all_missing:
        total_missing = sum(len(models) for models in all_missing.values())
        print(f"\nFound {total_missing} missing models:\n")

        for manufacturer, models in all_missing.items():
            print(f"{manufacturer} ({len(models)} models):")
            for model in models:
                print(f"  - {model}")
            print()
    else:
        print("\nNo missing models found. All CSV models are in the yml files.")


if __name__ == "__main__":
    main()
