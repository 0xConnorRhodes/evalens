#!/usr/bin/env -S uv run
"""
Update CAMDB YAML files with Verkada Hardware Compatibility List (HCL) information.

This script reads the Verkada Command Connector Compatibility CSV file and updates
the camera database YAML files with verkada_hcl information for each camera model.

HCL file is located in working_files/Verkada Command Connector Compatibility.csv
"""

import csv
import os
import re
import yaml
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class CustomYAMLDumper(yaml.SafeDumper):
    """Custom YAML dumper that formats onvif_profile lists in flow style."""
    pass


def represent_dict(dumper, data):
    """Custom representer for dictionaries to handle onvif_profile formatting."""
    # Check if this dict contains onvif_profile
    if 'onvif_profile' in data and isinstance(data['onvif_profile'], list):
        # Create a copy of the data to modify
        data_copy = data.copy()
        # The onvif_profile will be handled by the list representer
        return dumper.represent_dict(data_copy.items())
    return dumper.represent_dict(data.items())


def represent_list(dumper, data):
    """Custom representer for lists to handle onvif_profile formatting."""
    # Check if we're in the context of onvif_profile by looking at the current mapping context
    # This is a bit of a hack, but we'll check the dumper's events to see if we're under onvif_profile
    return dumper.represent_list(data)


# Register custom representers
CustomYAMLDumper.add_representer(dict, represent_dict)
CustomYAMLDumper.add_representer(list, represent_list)


def normalize_manufacturer_name(name: str) -> str:
    """Normalize manufacturer names for comparison."""
    # Handle common variations and normalize
    name = name.strip().lower()

    # Common manufacturer name mappings
    mappings = {
        "axis communications": "axis",
        "hanwha techwin": "hanwha",
        "i-pro/panasonic": "panasonic",
        "sony": "sony",
        "vivotek": "vivotek",
        "bosch": "bosch"
    }

    for full_name, short_name in mappings.items():
        if full_name in name:
            return short_name

    return name


def normalize_model_name(model: str) -> str:
    """Normalize model names for comparison."""
    # Remove common prefixes and suffixes, normalize case
    model = model.strip()

    # Remove common manufacturer prefixes
    prefixes_to_remove = [
        "DS-", "IPC-", "DH-", "DHI-", "HIKVISION ",
        "WV-", "i-PRO_", "FD", "FE", "IB", "IT", "MA", "MD", "MS", "SD",
        "VIVOTEK ", "SNC-", "SRG-", "AXIS ", "Q", "P", "M", "F", "D"
    ]

    model_normalized = model
    for prefix in prefixes_to_remove:
        if model_normalized.startswith(prefix):
            model_normalized = model_normalized[len(prefix):]
            break

    return model_normalized.strip()


def load_verkada_hcl_csv(csv_path: str) -> Dict[str, List[Dict]]:
    """Load the Verkada HCL CSV and group by manufacturer."""
    hcl_data = {}

    with open(csv_path, 'r', encoding='utf-8') as f:
        # Skip the header lines
        lines = f.readlines()

        # Find the actual CSV header (starts with "Manufacturer")
        csv_start = None
        for i, line in enumerate(lines):
            if line.startswith("Manufacturer,"):
                csv_start = i
                break

        if csv_start is None:
            raise ValueError("Could not find CSV header in file")

        # Parse CSV from the correct starting point
        csv_reader = csv.DictReader(lines[csv_start:])

        for row in csv_reader:
            manufacturer = row['Manufacturer'].strip()
            model = row['Model Name'].strip()
            firmware = row['Minimum Firmware Supported'].strip()
            notes = row['Notes'].strip()

            # Skip empty rows
            if not manufacturer or not model:
                continue

            normalized_mfg = normalize_manufacturer_name(manufacturer)

            if normalized_mfg not in hcl_data:
                hcl_data[normalized_mfg] = []

            hcl_data[normalized_mfg].append({
                'original_manufacturer': manufacturer,
                'original_model': model,
                'normalized_model': normalize_model_name(model),
                'firmware': firmware if firmware else None,
                'notes': notes if notes else None
            })

    return hcl_data


def load_yaml_file(file_path: str) -> List[Dict]:
    """Load a YAML file and return the list of cameras."""
    with open(file_path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f) or []


def save_yaml_file(file_path: str, data: List[Dict]) -> None:
    """Save data to a YAML file with proper formatting."""
    with open(file_path, 'w', encoding='utf-8') as f:
        # Write each camera item separately with separators
        for i, camera in enumerate(data):
            # Convert onvif_profile to flow style if it exists
            if 'onvif_profile' in camera and isinstance(camera['onvif_profile'], list):
                # Create a copy to avoid modifying the original data
                camera_copy = camera.copy()
                # We'll handle this with post-processing of the YAML output
            else:
                camera_copy = camera

            # Dump the camera data
            yaml_output = yaml.dump([camera_copy], default_flow_style=False, sort_keys=False,
                                   allow_unicode=True, width=float('inf'), Dumper=CustomYAMLDumper)

            # Post-process to convert onvif_profile to flow style
            if 'onvif_profile' in camera and isinstance(camera['onvif_profile'], list):
                # Replace the block style list with flow style
                import re
                pattern = r'(\s+onvif_profile:)\n((?:\s+- [^\n]+\n?)+)'
                def replace_onvif_profile(match):
                    indent = match.group(1)
                    # Extract the list items
                    items = re.findall(r'\s+- ([^\n]+)', match.group(2))
                    # Format as flow style with proper quoting
                    formatted_items = [f'"{item.strip()}"' for item in items]
                    return f'{indent} [{', '.join(formatted_items)}]\n'

                yaml_output = re.sub(pattern, replace_onvif_profile, yaml_output)

            f.write(yaml_output)
            # Add separator between items (except after the last item)
            if i < len(data) - 1:
                f.write('\n')


def find_model_match(yaml_model: str, hcl_models: List[Dict]) -> Optional[Dict]:
    """Find a matching model in the HCL data."""
    yaml_normalized = normalize_model_name(yaml_model)

    for hcl_model in hcl_models:
        # Try exact match first
        if yaml_model.lower() == hcl_model['original_model'].lower():
            return hcl_model

        # Try normalized match
        if yaml_normalized.lower() == hcl_model['normalized_model'].lower():
            return hcl_model

        # Try substring match (in both directions)
        if (yaml_normalized.lower() in hcl_model['normalized_model'].lower() or
            hcl_model['normalized_model'].lower() in yaml_normalized.lower()):
            return hcl_model

    return None


def update_camera_with_hcl(camera: Dict, hcl_match: Optional[Dict]) -> None:
    """Update a camera dictionary with HCL information."""
    if hcl_match:
        verkada_hcl = {
            'listed': True
        }

        # Check if notes contain "RTSP support only"
        if hcl_match['notes'] and 'RTSP support only' in hcl_match['notes']:
            verkada_hcl['rtsp_only'] = True

        # Add notes if available (strip trailing whitespace)
        if hcl_match['notes']:
            verkada_hcl['notes'] = hcl_match['notes'].rstrip()

        # Add minimum firmware version if available
        if hcl_match['firmware']:
            verkada_hcl['minimum_firmware_version'] = hcl_match['firmware']

        camera['verkada_hcl'] = verkada_hcl
    else:
        camera['verkada_hcl'] = {'listed': False}


def process_manufacturer_file(yaml_path: str, hcl_data: Dict[str, List[Dict]],
                            manufacturer: str) -> Tuple[int, int]:
    """Process a single manufacturer YAML file."""
    print(f"Processing {manufacturer}...")

    # Load the YAML file
    cameras = load_yaml_file(yaml_path)

    # Get HCL data for this manufacturer
    manufacturer_hcl = hcl_data.get(manufacturer, [])

    matched_count = 0
    total_count = len(cameras)

    # Process each camera
    for camera in cameras:
        model = camera.get('model', '')
        if not model:
            continue

        # Find matching HCL entry
        hcl_match = find_model_match(model, manufacturer_hcl)

        # Update camera with HCL information
        update_camera_with_hcl(camera, hcl_match)

        if hcl_match:
            matched_count += 1
            print(f"  Matched: {model} -> {hcl_match['original_model']}")
        else:
            print(f"  Not found: {model}")

    # Save the updated YAML file
    save_yaml_file(yaml_path, cameras)

    return matched_count, total_count


def main():
    """Main function to update all manufacturer YAML files with HCL data."""
    # Paths
    script_dir = Path(__file__).parent
    project_root = script_dir.parent
    csv_path = project_root / "working_files" / "Verkada Command Connector Compatibility.csv"
    data_dir = project_root / "data"

    # Manufacturer file mapping (YAML filename -> manufacturer key)
    manufacturer_files = {
        'axis.yml': 'axis',
        'bosch.yml': 'bosch',
        'hanwha.yml': 'hanwha',
        'panasonic.yml': 'panasonic',
        'sony.yml': 'sony',
        'vivotek.yml': 'vivotek'
    }

    print("Loading Verkada HCL data...")
    try:
        hcl_data = load_verkada_hcl_csv(str(csv_path))
        print(f"Loaded HCL data for {len(hcl_data)} manufacturers")

        # Print summary of HCL data
        for mfg, models in hcl_data.items():
            print(f"  {mfg}: {len(models)} models")

    except Exception as e:
        print(f"Error loading CSV: {e}")
        return 1

    print("\nProcessing manufacturer YAML files...")

    total_matched = 0
    total_cameras = 0

    for yaml_file, manufacturer in manufacturer_files.items():
        yaml_path = data_dir / yaml_file

        if not yaml_path.exists():
            print(f"Warning: {yaml_path} does not exist, skipping...")
            continue

        try:
            matched, total = process_manufacturer_file(str(yaml_path), hcl_data, manufacturer)
            total_matched += matched
            total_cameras += total
            print(f"  {manufacturer}: {matched}/{total} cameras matched")

        except Exception as e:
            print(f"Error processing {yaml_file}: {e}")

    print(f"\nSummary:")
    print(f"Total cameras processed: {total_cameras}")
    print(f"Total HCL matches found: {total_matched}")
    print(f"Match rate: {total_matched/total_cameras*100:.1f}%" if total_cameras > 0 else "No cameras processed")

    return 0


if __name__ == "__main__":
    exit(main())
