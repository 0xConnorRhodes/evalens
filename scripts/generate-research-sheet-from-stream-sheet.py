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
- As a user, I want to provide a CSV file path as a command-line argument to import camera data.
- As a user, I want to interactively map columns from the input CSV to required fields: Model, Manufacturer, and IP Address using fzf.
- As a user, I want to choose manufacturer data source with a "Choose from camdb" option for future implementation.
- As a user, I want the script to deduplicate rows by IP Address with conflict detection.
- As a user, I want the script to enrich data using YAML lookup files for technical specifications.
- As a user, I want to generate a new CSV with Model, Count, Lens Type, Environment, Form Factor, Resolution, and Verkada Equivalent columns.
- As a user, I want fields to remain blank in the output if the specific data point is missing in the YAML source.
"""

import argparse
import csv
import sys
import shlex
import os
from collections import defaultdict
from pathlib import Path

import yaml
from iterfzf import iterfzf

from src.calculate_verkada_equivalents import get_verkada_equivalent

def load_yaml_db(file_path: Path) -> dict:
    """Loads YAML and creates a lookup dict by model name, including matches."""
    if not file_path.exists():
        print(f"Warning: Database file {file_path} not found.")
        return {}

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

def deduplicate_by_ip(rows: list, model_col: str, manufacturer_col: str, ip_col: str) -> dict:
    """Groups rows by IP and handles deduplication with conflict detection."""
    ip_groups = defaultdict(list)

    # Group rows by IP address
    for row in rows:
        ip = row.get(ip_col, "").strip()
        if ip:
            ip_groups[ip].append(row)

    # Process each IP group
    deduplicated = {}
    for ip, group in ip_groups.items():
        if len(group) == 1:
            # Single row for this IP
            row = group[0]
            model = row.get(model_col, "").strip()
            manufacturer = row.get(manufacturer_col, "").strip()
            if model and manufacturer:
                key = (model, manufacturer)
                deduplicated[key] = deduplicated.get(key, 0) + 1
        else:
            # Multiple rows for same IP - check for conflicts
            models = {row.get(model_col, "").strip() for row in group}
            manufacturers = {row.get(manufacturer_col, "").strip() for row in group}

            # Remove empty strings
            models.discard("")
            manufacturers.discard("")

            if len(models) > 1 or len(manufacturers) > 1:
                print(f"Error: Conflicting data for IP {ip}")
                print(f"  Models: {models}")
                print(f"  Manufacturers: {manufacturers}")
                print("Manual investigation required.")
                sys.exit(1)

            # All rows have same model/manufacturer
            if models and manufacturers:
                model = next(iter(models))
                manufacturer = next(iter(manufacturers))
                key = (model, manufacturer)
                deduplicated[key] = deduplicated.get(key, 0) + len(group)

    return deduplicated

def choose_from_camdb() -> str:
    """Placeholder function for future implementation of camdb manufacturer selection."""
    print("Choose from camdb functionality not yet implemented.")
    return ""

def main():
    parser = argparse.ArgumentParser(description="Enrich camera data CSV with technical specifications.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    # Configure FZF environment
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=right:30%"

    # 1. Read Headers and Prompt for Column Mapping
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

    # Auto-match IP Address column
    ip_col = None
    for header in headers:
        if header.lower() == "ip address":
            ip_col = header
            print(f"Auto-detected IP Address column: {ip_col}")
            break

    # Column mapping
    model_col = iterfzf(headers, prompt="Select the column containing Camera Models: ", **fzf_kwargs)
    if not model_col:
        print("No model column selected. Exiting.")
        sys.exit(1)

    manufacturer_col = iterfzf(headers, prompt="Select the column containing Manufacturer/Type: ", **fzf_kwargs)
    if not manufacturer_col:
        print("No manufacturer column selected. Exiting.")
        sys.exit(1)

    # Only prompt for IP column if not auto-detected
    if not ip_col:
        ip_col = iterfzf(headers, prompt="Select the column containing IP Address: ", **fzf_kwargs)
        if not ip_col:
            print("No IP address column selected. Exiting.")
            sys.exit(1)

    # 2. Parse CSV and Deduplicate
    rows = []
    with open(args.input_csv, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    model_counts = deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col)

    if not model_counts:
        print("No valid camera models found after deduplication.")
        sys.exit(1)

    # 3. Determine manufacturer for YAML lookup
    manufacturers = {manufacturer for (model, manufacturer), count in model_counts.items()}

    if len(manufacturers) == 1:
        # Single manufacturer detected
        manufacturer = next(iter(manufacturers))
        print(f"Detected manufacturer: {manufacturer}")

        # Map common manufacturer names to YAML filenames
        manufacturer_mapping = {
            "VIVOTEK": "vivotek",
            "Panasonic": "panasonic",
            "i-PRO": "panasonic",
            "Sony": "sony",
            "Axis": "axis",
            "Hanwha": "hanwha"
        }

        yaml_name = manufacturer_mapping.get(manufacturer, manufacturer.lower())

    else:
        # Multiple manufacturers - let user choose
        manufacturer_options = list(manufacturers) + ["Choose from camdb"]

        selected_manufacturer = iterfzf(
            manufacturer_options,
            prompt="Multiple manufacturers detected. Select data source: "
        )

        if not selected_manufacturer:
            print("No manufacturer selected. Exiting.")
            sys.exit(1)

        if selected_manufacturer == "Choose from camdb":
            yaml_name = choose_from_camdb()
            if not yaml_name:
                sys.exit(1)
        else:
            manufacturer_mapping = {
                "VIVOTEK": "vivotek",
                "Panasonic": "panasonic",
                "i-PRO": "panasonic",
                "Sony": "sony",
                "Axis": "axis",
                "Hanwha": "hanwha"
            }
            yaml_name = manufacturer_mapping.get(selected_manufacturer, selected_manufacturer.lower())

    # 4. Load YAML database
    data_dir = Path.home() / "code" / "camdb" / "data"
    yaml_file = data_dir / f"{yaml_name}.yml"

    db = load_yaml_db(yaml_file)

    if not db:
        print(f"Warning: No data found in {yaml_file}. Proceeding with blank technical specifications.")

    # 5. Generate output
    output_rows = []

    # Sort by count descending
    for (model, manufacturer), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
        specs = db.get(model, {})

        lens_type = get_lens_type(specs.get("varifocal"))
        environment = specs.get("environment", "")
        form_factor = specs.get("form_factor", "")
        resolution = specs.get("resolution", "")

        verkada_equivalent = get_verkada_equivalent(
            resolution=resolution,
            environment=environment,
            form_factor=form_factor,
            lens_type=lens_type
        )

        row = {
            "Model": model,
            "Count": count,
            "Lens Type": lens_type,
            "Environment": environment,
            "Form Factor": form_factor,
            "Resolution": resolution,
            "Verkada Equivalent": verkada_equivalent,
        }
        output_rows.append(row)

    # 6. Write Output
    output_file = f"{args.input_csv.stem}-enriched{args.input_csv.suffix}"
    fieldnames = ["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent"]

    with open(output_file, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Successfully wrote {len(output_rows)} rows to {output_file}")

if __name__ == "__main__":
    main()
