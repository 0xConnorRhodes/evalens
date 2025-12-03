#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
#   "iterfzf",
# ]
# ///
"""
Generate CCQ Form from Stream Sheet

Script to generate a CCQ (Camera Configuration and Qualification) form from a stream sheet CSV.
The output contains camera manufacturer, model, compatibility, firmware information, count, and additional notes.

Requirements:
- Input CSV file with camera data (similar to testfiles/Verkada_cigms.csv)
- Outputs CSV with columns: Manufacturer, Model, Compatibility, (blank), Firmware, (blank), Count, Additional Notes
- Count calculation uses IP-based deduplication
- Compatibility information is pulled from YAML data files based on ONVIF profiles
- Manufacturer name lookup requires entry in alternate_manufacturer_names.yml (case-insensitive matching)
- Script will error if manufacturer is not found in alternate_manufacturer_names.yml
- Optional --accept-duplicate-ips flag allows counting all cameras even when the same IP address appears with different models or manufacturers (useful for cameras on different networks sharing IPs)
"""

import argparse
import csv
import sys
import shlex
import os
from pathlib import Path

import yaml
from iterfzf import iterfzf

from src.count_calculator import calculate_model_counts


def load_alternate_manufacturer_names(data_dir: Path) -> dict:
    """
    Load alternate manufacturer names mapping from YAML.

    Returns a dict mapping lowercase manufacturer names to their YAML file names.
    """
    alt_names_file = data_dir / "meta" / "alternate_manufacturer_names.yml"

    if not alt_names_file.exists():
        print(f"Warning: Alternate names file {alt_names_file} not found.")
        return {}

    with open(alt_names_file, "r") as f:
        data = yaml.safe_load(f)

    # Build a lookup dict: lowercase name -> yaml filename
    name_to_file = {}
    if data:
        for manufacturer_key, config in data.items():
            yaml_file = config.get("file")
            names = config.get("names", [])

            if yaml_file:
                for name in names:
                    name_to_file[name.lower()] = yaml_file.replace(".yml", "")

    return name_to_file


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


def get_compatibility_status(specs) -> str:
    """
    Determine compatibility status based on Verkada HCL status or ONVIF profile.

    Args:
        specs: Camera specifications dictionary from YAML

    Returns:
        Compatibility status string based on HCL listing or ONVIF profile
    """
    # First check if camera is listed in Verkada HCL
    verkada_hcl = specs.get("verkada_hcl", {})
    if verkada_hcl.get("listed"):
        if verkada_hcl.get("rstp_only"):
            return "Validated RTSP Camera in HCL"
        else:
            return "Part of the HCL"

    # Fallback to ONVIF profile check
    onvif_profile = specs.get("onvif_profile")
    if onvif_profile is None:
        return "Unknown"

    # Handle different data types for onvif_profile
    if isinstance(onvif_profile, list):
        # Check if "S" is in the list
        return "ONVIF Profile S Conformant" if "S" in onvif_profile else "Unknown"
    elif isinstance(onvif_profile, str):
        # Check if "S" is in the string
        return "ONVIF Profile S Conformant" if "S" in onvif_profile else "Unknown"
    else:
        # For any other type, return Unknown
        return "Unknown"


def should_add_onvif_note(onvif_profile) -> bool:
    """
    Determine if we should add a note about unspecified ONVIF profile.

    Args:
        onvif_profile: ONVIF profile information from YAML

    Returns:
        True if ONVIF profile is "unspecified", False otherwise
    """
    if isinstance(onvif_profile, str) and onvif_profile.lower() == "unspecified":
        return True
    return False


def choose_from_camdb() -> str:
    """Placeholder function for future implementation of camdb manufacturer selection."""
    print("Choose from camdb functionality not yet implemented.")
    return ""


def main():
    parser = argparse.ArgumentParser(description="Generate CCQ form from stream sheet CSV.")
    parser.add_argument("input_csv", type=Path, help="Path to input CSV file")
    parser.add_argument(
        "--accept-duplicate-ips",
        action="store_true",
        help="Accept and count all cameras even when the same IP address appears with different models or manufacturers (useful for cameras on different networks sharing IPs)"
    )
    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.")
        sys.exit(1)

    # Configure FZF environment
    current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
    os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=right:40%"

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
    model_col = iterfzf(headers, prompt="Select Models Column: ", **fzf_kwargs)
    if not model_col:
        print("No model column selected. Exiting.")
        sys.exit(1)

    manufacturer_options = headers + ["Custom (enter your own)"]
    manufacturer_col = iterfzf(manufacturer_options, prompt="Select Manufacturer Column: ", **fzf_kwargs)
    if not manufacturer_col:
        print("No manufacturer column selected. Exiting.")
        sys.exit(1)

    # Handle custom manufacturer option
    custom_manufacturer = None
    if manufacturer_col == "Custom (enter your own)":
        custom_manufacturer = input("Enter custom manufacturer name: ").strip()
        if not custom_manufacturer:
            print("No custom manufacturer entered. Exiting.")
            sys.exit(1)
        manufacturer_col = None  # Set to None since we're using custom value

    firmware_options = headers + ["None"]
    firmware_col = iterfzf(firmware_options, prompt="Select Firmware Column: ", **fzf_kwargs)
    if not firmware_col:
        print("No firmware column selected. Exiting.")
        sys.exit(1)

    # Only prompt for IP column if not auto-detected
    if not ip_col:
        ip_col = iterfzf(headers, prompt="Select IP Address Column: ", **fzf_kwargs)
        if not ip_col:
            print("No IP address column selected. Exiting.")
            sys.exit(1)

    # 2. Parse CSV and Calculate Counts
    rows = []
    with open(args.input_csv, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    # Use custom manufacturer if provided, otherwise use column
    if custom_manufacturer:
        # When using custom manufacturer, we need to modify the count calculation
        # to use the custom value instead of the column value
        # Create temporary rows with custom manufacturer for counting
        temp_rows = []
        for row in rows:
            temp_row = row.copy()
            temp_row["_custom_manufacturer"] = custom_manufacturer
            temp_rows.append(temp_row)

        model_counts = calculate_model_counts(
            temp_rows,
            model_col,
            "_custom_manufacturer",
            ip_col,
            accept_duplicate_ips=args.accept_duplicate_ips
        )
    else:
        model_counts = calculate_model_counts(
            rows,
            model_col,
            manufacturer_col,
            ip_col,
            accept_duplicate_ips=args.accept_duplicate_ips
        )

    if not model_counts:
        print("No valid camera models found after deduplication.")
        sys.exit(1)

    # 3. Determine manufacturer for YAML lookup
    data_dir = Path.home() / "code" / "camdb" / "data"

    # Load alternate manufacturer names mapping
    alt_names_lookup = load_alternate_manufacturer_names(data_dir)

    if custom_manufacturer:
        # Use the custom manufacturer value
        manufacturers = {custom_manufacturer}
    else:
        manufacturers = {manufacturer for (model, manufacturer), count in model_counts.items()}

    if len(manufacturers) == 1:
        # Single manufacturer detected or custom manufacturer provided
        manufacturer = next(iter(manufacturers))
        print(f"Using manufacturer: {manufacturer}")

        # Lookup manufacturer in alternate names (case-insensitive)
        yaml_name = alt_names_lookup.get(manufacturer.lower())

        if not yaml_name:
            print(f"Error: Manufacturer '{manufacturer}' not found in alternate_manufacturer_names.yml")
            print(f"Please add an entry for this manufacturer in {data_dir / 'meta' / 'alternate_manufacturer_names.yml'}")
            sys.exit(1)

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
            # Lookup manufacturer in alternate names (case-insensitive)
            yaml_name = alt_names_lookup.get(selected_manufacturer.lower())

            if not yaml_name:
                print(f"Error: Manufacturer '{selected_manufacturer}' not found in alternate_manufacturer_names.yml")
                print(f"Please add an entry for this manufacturer in {data_dir / 'meta' / 'alternate_manufacturer_names.yml'}")
                sys.exit(1)

    # 4. Load YAML database
    yaml_file = data_dir / f"{yaml_name}.yml"

    db = load_yaml_db(yaml_file)

    if not db:
        print(f"Warning: No data found in {yaml_file}. Proceeding with blank compatibility information.")

    # 5. Generate output rows
    output_rows = []

    # Get firmware information for each model by finding first occurrence
    model_firmware = {}
    if firmware_col == "None":
        # If user selected "None", use default message for all models
        for (model, manufacturer_name), count in model_counts.items():
            model_firmware[(model, manufacturer_name)] = "Customer did not provide this information in their VMS export"
    else:
        for row in rows:
            model = row.get(model_col, "").strip()

            if custom_manufacturer:
                manufacturer_name = custom_manufacturer
            else:
                manufacturer_name = row.get(manufacturer_col, "").strip()

            firmware = row.get(firmware_col, "").strip()

            if model and manufacturer_name and firmware:
                key = (model, manufacturer_name)
                if key not in model_firmware:
                    model_firmware[key] = firmware

    # Sort by count descending
    for (model, manufacturer_name), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
        specs = db.get(model, {})

        # Get compatibility based on Verkada HCL status or ONVIF profile
        compatibility = get_compatibility_status(specs)

        # Get firmware for this model
        firmware = model_firmware.get((model, manufacturer_name), "")

        # Determine additional notes
        additional_notes = ""

        # Only add ONVIF notes if camera is not in HCL (i.e., compatibility was determined by ONVIF)
        verkada_hcl = specs.get("verkada_hcl", {})
        if not verkada_hcl.get("listed"):
            onvif_profile = specs.get("onvif_profile")
            if should_add_onvif_note(onvif_profile):
                additional_notes = "ONVIF listed in datasheet but profile unspecified"

        row = {
            "Manufacturer": manufacturer_name,
            "Model": model,
            "Compatibility": compatibility,
            "": "",  # Blank column D
            "Firmware": firmware,
            " ": "",  # Blank column F (using space to differentiate)
            "Count": count,
            "Additional Notes": additional_notes,
        }
        output_rows.append(row)

    # 6. Write Output
    output_file = f"{args.input_csv.stem}-ccq-form{args.input_csv.suffix}"
    # add blank columns D and F to match Sergio's template sheet for pasting
    fieldnames = ["Manufacturer", "Model", "", "Compatibility", "Firmware", " ", "Count", "Additional Notes"]

    with open(output_file, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Successfully wrote {len(output_rows)} rows to {output_file}")


if __name__ == "__main__":
    main()
