#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
#   "iterfzf",
# ]
# ///
"""
Merge Missing Models

Script to find camera models in a CSV that aren't in the manufacturer's yml file
and add them with minimal data (manufacturer and model). After adding models,
optionally runs update-camdb-from-verkada-hcl.py to populate HCL data.
"""

import argparse
import csv
import sys
import shlex
import os
import subprocess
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


def load_yaml_file(yaml_file: Path) -> list:
    """
    Load all entries from a YAML file.

    Args:
        yaml_file: Path to the YAML file

    Returns:
        List of camera entries
    """
    if not yaml_file.exists():
        return []

    with open(yaml_file, "r") as f:
        return yaml.safe_load(f) or []


def save_yaml_file(yaml_file: Path, data: list) -> None:
    """
    Save data to a YAML file with proper formatting.

    Args:
        yaml_file: Path to the YAML file
        data: List of camera entries
    """
    with open(yaml_file, "w") as f:
        # Write each camera item separately with separators
        for i, camera in enumerate(data):
            yaml_output = yaml.dump(
                [camera],
                default_flow_style=False,
                sort_keys=False,
                allow_unicode=True,
                width=float("inf"),
            )
            f.write(yaml_output)
            # Add separator between items (except after the last item)
            if i < len(data) - 1:
                f.write("\n")


def create_camera_entry(manufacturer: str, model: str) -> dict:
    """
    Create a minimal camera entry with manufacturer and model.

    Args:
        manufacturer: Camera manufacturer name
        model: Camera model number

    Returns:
        Dictionary with minimal camera data
    """
    return {"manufacturer": manufacturer, "model": model}


def main():
    parser = argparse.ArgumentParser(
        description="Find camera models in CSV that aren't in the manufacturer's yml file and add them."
    )
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing to files",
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
    yaml_files_to_update = {}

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
            yaml_files_to_update[manufacturer] = (yaml_file, sorted(missing))

    # Print results
    if all_missing:
        total_missing = sum(len(models) for models in all_missing.values())
        print(f"\nFound {total_missing} missing models:\n")

        for manufacturer, models in all_missing.items():
            print(f"{manufacturer} ({len(models)} models):")
            for model in models:
                print(f"  - {model}")
            print()

        if args.dry_run:
            print("DRY RUN: Would add the above models to their respective YAML files.")
            print("Run again without --dry-run to make changes.")
            return

        # Add missing models to YAML files
        print("Adding missing models to YAML files...")
        for manufacturer, (yaml_file, models) in yaml_files_to_update.items():
            print(f"  Updating {yaml_file.name} with {len(models)} new models...")

            # Load existing data
            existing_data = load_yaml_file(yaml_file)

            # Get proper manufacturer name from existing data
            proper_manufacturer_name = manufacturer
            if existing_data:
                proper_manufacturer_name = existing_data[0].get("manufacturer", manufacturer)

            # Add new models
            for model in models:
                new_entry = create_camera_entry(proper_manufacturer_name, model)
                existing_data.append(new_entry)

            # Save updated data
            save_yaml_file(yaml_file, existing_data)
            print(f"    Added {len(models)} models for {manufacturer}")

        print("\nMissing models added successfully.")

        # Update HCL data using the update script
        if not args.no_update_hcl:
            hcl_csv = Path(__file__).parent.parent / "testfiles" / "Verkada Command Connector Compatibility.csv"
            if not hcl_csv.exists():
                print("\nSkipping HCL update: HCL CSV file not found at:")
                print(f"  {hcl_csv}")
                print("To update HCL data later, place the Verkada HCL CSV in testfiles/ and run update-camdb-from-verkada-hcl.py")
            else:
                print("\nUpdating HCL data for newly added models...")
                update_script = Path(__file__).parent / "update-camdb-from-verkada-hcl.py"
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
        print("\nNo missing models found. All CSV models are in the yml files.")


if __name__ == "__main__":
    main()
