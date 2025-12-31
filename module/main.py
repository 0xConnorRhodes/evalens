"""
CamDB Client - Main camera database management class.

This module provides a unified interface for all camera database operations,
including updating from HCL, merging missing models, and generating various output formats.
"""

import csv
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml
from iterfzf import iterfzf

# Import existing helper modules
import sys
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
from src.calculate_verkada_equivalents import get_verkada_equivalent
from src.count_calculator import calculate_model_counts


class CustomYAMLDumper(yaml.SafeDumper):
    """Custom YAML dumper for proper formatting."""
    pass


def represent_list(dumper, data):
    """Custom list representer."""
    return dumper.represent_list(data)


CustomYAMLDumper.add_representer(list, represent_list)


class CamDBClient:
    """
    Client for camera database operations.

    This class provides methods to:
    - Update database from Verkada HCL
    - Merge missing models from CSV files
    - Generate CCQ forms
    - Generate research sheets
    """

    def __init__(self, data_dir: Optional[Path] = None):
        """
        Initialize the CamDB client.

        Args:
            data_dir: Path to data directory (defaults to project data directory)
        """
        if data_dir is None:
            # Default to project data directory
            script_dir = Path(__file__).parent
            data_dir = script_dir.parent / "data"

        self.data_dir = Path(data_dir)
        self._alt_names_cache = None
        self._verkada_db_cache = None

    # ========================================================================
    # YAML Utility Methods
    # ========================================================================

    def load_yaml_models(self, yaml_file: Path) -> set:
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
                    for alias in entry.get("also_matches", []):
                        models.add(alias)

        return models

    def load_yaml_file(self, yaml_file: Path) -> list:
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

    def save_yaml_file(self, yaml_file: Path, data: list) -> None:
        """
        Save data to a YAML file with proper formatting.

        Args:
            yaml_file: Path to the YAML file
            data: List of camera entries
        """
        with open(yaml_file, "w") as f:
            for i, camera in enumerate(data):
                yaml_output = yaml.dump(
                    [camera],
                    default_flow_style=False,
                    sort_keys=False,
                    allow_unicode=True,
                    width=float("inf"),
                    Dumper=CustomYAMLDumper
                )

                # Post-process to convert onvif_profile to flow style
                if 'onvif_profile' in camera and isinstance(camera['onvif_profile'], list):
                    pattern = r'(\s+onvif_profile:)\n((?:\s+- [^\n]+\n?)+)'
                    def replace_onvif_profile(match):
                        indent = match.group(1)
                        items = re.findall(r'\s+- ([^\n]+)', match.group(2))
                        formatted_items = [f'"{item.strip()}"' for item in items]
                        return f'{indent} [{', '.join(formatted_items)}]\n'
                    yaml_output = re.sub(pattern, replace_onvif_profile, yaml_output)

                f.write(yaml_output)
                if i < len(data) - 1:
                    f.write("\n")

    def load_yaml_db(self, file_path: Path) -> dict:
        """
        Load YAML and create a lookup dict by model name, including matches.

        Args:
            file_path: Path to the YAML file

        Returns:
            Dictionary mapping model names to camera entries
        """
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
                for alias in entry.get("also_matches", []):
                    lookup[alias] = entry
        return lookup

    # ========================================================================
    # CSV Utility Methods
    # ========================================================================

    def read_csv_headers(self, csv_path: Path) -> List[str]:
        """
        Read headers from a CSV file.

        Args:
            csv_path: Path to the CSV file

        Returns:
            List of column headers
        """
        try:
            with open(csv_path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                return next(reader)
        except StopIteration:
            print("Error: CSV file is empty.")
            sys.exit(1)

    def create_preview_script(self, csv_path: Path) -> str:
        """
        Create a Python preview script for fzf column preview.

        Args:
            csv_path: Path to the CSV file

        Returns:
            String containing the preview script
        """
        csv_path_resolved = csv_path.resolve()
        return f"""
import csv, sys, itertools, os
try:
    column_name = sys.argv[1] if len(sys.argv) > 1 else ""
    if not column_name:
        print("Select a column to preview data")
        sys.exit(0)

    with open(r'{csv_path_resolved}', encoding='utf-8-sig') as f:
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

    def select_column_with_fzf(self, headers: List[str], prompt: str, csv_path: Path) -> Optional[str]:
        """
        Interactively select a CSV column using fzf.

        Args:
            headers: List of column headers
            prompt: Prompt text for selection
            csv_path: Path to the CSV file

        Returns:
            Selected column name or None
        """
        current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
        os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=right:40%"

        preview_script = self.create_preview_script(csv_path)
        col_preview_cmd = f"python3 -c {shlex.quote(preview_script)} {{}}"

        return iterfzf(headers, prompt=prompt, preview=col_preview_cmd)

    def auto_detect_ip_column(self, headers: List[str]) -> Optional[str]:
        """
        Auto-detect the IP Address column.

        Args:
            headers: List of column headers

        Returns:
            IP column name if found, None otherwise
        """
        for header in headers:
            if header.lower() == "ip address":
                return header
        return None

    # ========================================================================
    # Manufacturer Mapping Methods
    # ========================================================================

    def load_alternate_manufacturer_names(self) -> dict:
        """
        Load alternate manufacturer names mapping from YAML.

        Returns:
            Dictionary mapping lowercase manufacturer names to YAML file names
        """
        if self._alt_names_cache is not None:
            return self._alt_names_cache

        alt_names_file = self.data_dir / "meta" / "alternate_manufacturer_names.yml"

        if not alt_names_file.exists():
            print(f"Warning: Alternate names file {alt_names_file} not found.")
            self._alt_names_cache = {}
            return self._alt_names_cache

        with open(alt_names_file, "r") as f:
            data = yaml.safe_load(f)

        name_to_file = {}
        if data:
            for manufacturer_key, config in data.items():
                yaml_file = config.get("file")
                names = config.get("names", [])

                if yaml_file:
                    for name in names:
                        name_to_file[name.lower()] = yaml_file.replace(".yml", "")

        self._alt_names_cache = name_to_file
        return self._alt_names_cache

    def map_manufacturer_to_yaml(self, manufacturer: str) -> Optional[str]:
        """
        Map manufacturer name to YAML filename.

        Args:
            manufacturer: Manufacturer name

        Returns:
            YAML filename without extension, or None if not found
        """
        alt_names = self.load_alternate_manufacturer_names()
        return alt_names.get(manufacturer.lower())

    # ========================================================================
    # HCL Update Method
    # ========================================================================

    def normalize_manufacturer_name(self, name: str) -> str:
        """Normalize manufacturer names for comparison."""
        name = name.strip().lower()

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

    def normalize_model_name(self, model: str) -> str:
        """Normalize model names for comparison."""
        model = model.strip()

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

    def load_verkada_hcl_csv(self, csv_path: Path) -> Dict[str, List[Dict]]:
        """Load the Verkada HCL CSV and group by manufacturer."""
        hcl_data = {}

        with open(csv_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()

            csv_start = None
            for i, line in enumerate(lines):
                if line.startswith("Manufacturer,"):
                    csv_start = i
                    break

            if csv_start is None:
                raise ValueError("Could not find CSV header in file")

            csv_reader = csv.DictReader(lines[csv_start:])

            for row in csv_reader:
                manufacturer = row['Manufacturer'].strip()
                model = row['Model Name'].strip()
                firmware = row['Minimum Firmware Supported'].strip()
                notes = row['Notes'].strip()

                if not manufacturer or not model:
                    continue

                normalized_mfg = self.normalize_manufacturer_name(manufacturer)

                if normalized_mfg not in hcl_data:
                    hcl_data[normalized_mfg] = []

                hcl_data[normalized_mfg].append({
                    'original_manufacturer': manufacturer,
                    'original_model': model,
                    'normalized_model': self.normalize_model_name(model),
                    'firmware': firmware if firmware else None,
                    'notes': notes if notes else None
                })

        return hcl_data

    def find_model_match(self, yaml_model: str, hcl_models: List[Dict]) -> Optional[Dict]:
        """Find a matching model in the HCL data."""
        yaml_normalized = self.normalize_model_name(yaml_model)

        for hcl_model in hcl_models:
            if yaml_model.lower() == hcl_model['original_model'].lower():
                return hcl_model

            if yaml_normalized.lower() == hcl_model['normalized_model'].lower():
                return hcl_model

            if (yaml_normalized.lower() in hcl_model['normalized_model'].lower() or
                hcl_model['normalized_model'].lower() in yaml_normalized.lower()):
                return hcl_model

        return None

    def update_camera_with_hcl(self, camera: Dict, hcl_match: Optional[Dict]) -> None:
        """Update a camera dictionary with HCL information."""
        if hcl_match:
            verkada_hcl = {'listed': True}

            if hcl_match['notes'] and 'RTSP support only' in hcl_match['notes']:
                verkada_hcl['rtsp_only'] = True

            if hcl_match['notes']:
                verkada_hcl['notes'] = hcl_match['notes'].rstrip()

            if hcl_match['firmware']:
                verkada_hcl['minimum_firmware_version'] = hcl_match['firmware']

            camera['verkada_hcl'] = verkada_hcl
        else:
            camera['verkada_hcl'] = {'listed': False}

    def update_db_from_hcl(self, hcl_csv_path: Optional[Path] = None) -> Tuple[int, int]:
        """
        Update CAMDB YAML files with Verkada HCL information.

        Args:
            hcl_csv_path: Path to HCL CSV file (defaults to working_files or testfiles)

        Returns:
            Tuple of (matched_count, total_count)
        """
        # Determine HCL CSV path
        if hcl_csv_path is None:
            # Try working_files first, then testfiles
            project_root = self.data_dir.parent
            hcl_csv_path = project_root / "working_files" / "Verkada Command Connector Compatibility.csv"
            if not hcl_csv_path.exists():
                hcl_csv_path = project_root / "testfiles" / "Verkada Command Connector Compatibility.csv"

        if not hcl_csv_path.exists():
            print(f"Error: HCL CSV file not found at {hcl_csv_path}")
            return (0, 0)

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
            hcl_data = self.load_verkada_hcl_csv(hcl_csv_path)
            print(f"Loaded HCL data for {len(hcl_data)} manufacturers")

            for mfg, models in hcl_data.items():
                print(f"  {mfg}: {len(models)} models")

        except Exception as e:
            print(f"Error loading CSV: {e}")
            return (0, 0)

        print("\nProcessing manufacturer YAML files...")

        total_matched = 0
        total_cameras = 0

        for yaml_file, manufacturer in manufacturer_files.items():
            yaml_path = self.data_dir / yaml_file

            if not yaml_path.exists():
                print(f"Warning: {yaml_path} does not exist, skipping...")
                continue

            try:
                print(f"Processing {manufacturer}...")
                cameras = self.load_yaml_file(yaml_path)
                manufacturer_hcl = hcl_data.get(manufacturer, [])

                matched_count = 0
                total_count = len(cameras)

                for camera in cameras:
                    model = camera.get('model', '')
                    if not model:
                        continue

                    hcl_match = self.find_model_match(model, manufacturer_hcl)
                    self.update_camera_with_hcl(camera, hcl_match)

                    if hcl_match:
                        matched_count += 1
                        print(f"  Matched: {model} -> {hcl_match['original_model']}")
                    else:
                        print(f"  Not found: {model}")

                self.save_yaml_file(yaml_path, cameras)

                total_matched += matched_count
                total_cameras += total_count
                print(f"  {manufacturer}: {matched_count}/{total_count} cameras matched")

            except Exception as e:
                print(f"Error processing {yaml_file}: {e}")

        print(f"\nSummary:")
        print(f"Total cameras processed: {total_cameras}")
        print(f"Total HCL matches found: {total_matched}")

        if total_cameras > 0:
            print(f"Match rate: {total_matched/total_cameras*100:.1f}%")

        return (total_matched, total_cameras)

    # ========================================================================
    # Merge Missing Models Method
    # ========================================================================

    def merge_missing_models(self, input_csv: Path, dry_run: bool = False, skip_hcl_update: bool = False) -> Dict[str, List[str]]:
        """
        Find camera models in CSV that aren't in YAML files and add them.

        Args:
            input_csv: Path to input CSV file
            dry_run: If True, preview changes without writing
            skip_hcl_update: If True, skip HCL update after adding models

        Returns:
            Dictionary mapping manufacturer names to lists of added models
        """
        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self.read_csv_headers(input_csv)

        # Select columns
        manufacturer_col = self.select_column_with_fzf(headers, "Select Manufacturer Column: ", input_csv)
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        model_col = self.select_column_with_fzf(headers, "Select Model Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        # Read CSV
        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        # Get unique manufacturers
        manufacturers = set()
        for row in rows:
            manufacturer = row.get(manufacturer_col, "").strip()
            if manufacturer:
                manufacturers.add(manufacturer)

        # Map manufacturer names to yaml files
        manufacturer_to_yaml = {
            "bosch": "bosch",
            "axis": "axis",
            "hanwha": "hanwha",
            "panasonic": "panasonic",
            "sony": "sony",
            "vivotek": "vivotek",
            "verkada": "verkada",
            "Bosch": "bosch",
            "Axis": "axis",
            "Hanwha": "hanwha",
            "Panasonic": "panasonic",
            "Sony": "sony",
            "VIVOTEK": "vivotek",
            "i-PRO": "panasonic",
        }

        # Find missing models
        all_missing = {}
        yaml_files_to_update = {}

        for manufacturer in sorted(manufacturers):
            yaml_name = manufacturer_to_yaml.get(manufacturer)
            if not yaml_name:
                yaml_name = manufacturer_to_yaml.get(manufacturer.lower())
                if not yaml_name:
                    print(f"Warning: Unknown manufacturer '{manufacturer}', skipping...")
                    continue

            yaml_file = self.data_dir / f"{yaml_name}.yml"
            yaml_models = self.load_yaml_models(yaml_file)

            csv_models = set()
            for row in rows:
                if row.get(manufacturer_col, "").strip() == manufacturer:
                    model = row.get(model_col, "").strip()
                    if model:
                        csv_models.add(model)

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

            if dry_run:
                print("DRY RUN: Would add the above models to their respective YAML files.")
                return all_missing

            # Add missing models
            print("Adding missing models to YAML files...")
            for manufacturer, (yaml_file, models) in yaml_files_to_update.items():
                print(f"  Updating {yaml_file.name} with {len(models)} new models...")

                existing_data = self.load_yaml_file(yaml_file)

                proper_manufacturer_name = manufacturer
                if existing_data:
                    proper_manufacturer_name = existing_data[0].get("manufacturer", manufacturer)

                for model in models:
                    new_entry = {"manufacturer": proper_manufacturer_name, "model": model}
                    existing_data.append(new_entry)

                self.save_yaml_file(yaml_file, existing_data)
                print(f"    Added {len(models)} models for {manufacturer}")

            print("\nMissing models added successfully.")

            # Update HCL data
            if not skip_hcl_update:
                print("\nUpdating HCL data for newly added models...")
                self.update_db_from_hcl()
            else:
                print("\nSkipping HCL update (--skip-hcl-update flag was set).")

        else:
            print("\nNo missing models found. All CSV models are in the yml files.")

        return all_missing

    # ========================================================================
    # CCQ Form Generation Method
    # ========================================================================

    def get_compatibility_status(self, specs: dict) -> str:
        """Determine compatibility status based on HCL or ONVIF profile."""
        verkada_hcl = specs.get("verkada_hcl", {})
        if verkada_hcl.get("listed"):
            if verkada_hcl.get("rstp_only"):
                return "Validated RTSP Camera in HCL"
            else:
                return "Part of the HCL"

        onvif_profile = specs.get("onvif_profile")
        if onvif_profile is None:
            return "Unknown"

        if isinstance(onvif_profile, list):
            return "ONVIF Profile S Conformant" if "S" in onvif_profile else "Unknown"
        elif isinstance(onvif_profile, str):
            return "ONVIF Profile S Conformant" if "S" in onvif_profile else "Unknown"
        else:
            return "Unknown"

    def should_add_onvif_note(self, onvif_profile) -> bool:
        """Determine if we should add a note about unspecified ONVIF profile."""
        if isinstance(onvif_profile, str) and onvif_profile.lower() == "unspecified":
            return True
        return False

    def generate_ccq_form(self, input_csv: Path, accept_duplicate_ips: bool = False) -> Path:
        """
        Generate CCQ form from stream sheet CSV.

        Args:
            input_csv: Path to input CSV file
            accept_duplicate_ips: If True, accept duplicate IPs with different models

        Returns:
            Path to generated output file
        """
        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self.read_csv_headers(input_csv)

        # Auto-detect IP column
        ip_col = self.auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        # Select columns
        model_col = self.select_column_with_fzf(headers, "Select Models Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_options = headers + ["Custom (enter your own)"]
        manufacturer_col = self.select_column_with_fzf(manufacturer_options, "Select Manufacturer Column: ", input_csv)
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        custom_manufacturer = None
        if manufacturer_col == "Custom (enter your own)":
            custom_manufacturer = input("Enter custom manufacturer name: ").strip()
            if not custom_manufacturer:
                print("No custom manufacturer entered. Exiting.")
                sys.exit(1)
            manufacturer_col = None

        firmware_options = headers + ["None"]
        firmware_col = self.select_column_with_fzf(firmware_options, "Select Firmware Column: ", input_csv)
        if not firmware_col:
            print("No firmware column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self.select_column_with_fzf(headers, "Select IP Address Column: ", input_csv)
            if not ip_col:
                print("No IP address column selected. Exiting.")
                sys.exit(1)

        # Parse CSV
        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        # Calculate counts
        if custom_manufacturer:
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
                accept_duplicate_ips=accept_duplicate_ips
            )
        else:
            model_counts = calculate_model_counts(
                rows,
                model_col,
                manufacturer_col,
                ip_col,
                accept_duplicate_ips=accept_duplicate_ips
            )

        if not model_counts:
            print("No valid camera models found after deduplication.")
            sys.exit(1)

        # Determine manufacturer
        alt_names_lookup = self.load_alternate_manufacturer_names()

        if custom_manufacturer:
            manufacturers = {custom_manufacturer}
        else:
            manufacturers = {manufacturer for (model, manufacturer), count in model_counts.items()}

        if len(manufacturers) == 1:
            manufacturer = next(iter(manufacturers))
            print(f"Using manufacturer: {manufacturer}")

            yaml_name = self.map_manufacturer_to_yaml(manufacturer)

            if not yaml_name:
                print(f"Error: Manufacturer '{manufacturer}' not found in alternate_manufacturer_names.yml")
                sys.exit(1)

        else:
            manufacturer_options = list(manufacturers)
            selected_manufacturer = iterfzf(
                manufacturer_options,
                prompt="Multiple manufacturers detected. Select data source: "
            )

            if not selected_manufacturer:
                print("No manufacturer selected. Exiting.")
                sys.exit(1)

            yaml_name = self.map_manufacturer_to_yaml(selected_manufacturer)

            if not yaml_name:
                print(f"Error: Manufacturer '{selected_manufacturer}' not found in alternate_manufacturer_names.yml")
                sys.exit(1)

        # Load YAML database
        yaml_file = self.data_dir / f"{yaml_name}.yml"
        db = self.load_yaml_db(yaml_file)

        if not db:
            print(f"Warning: No data found in {yaml_file}. Proceeding with blank compatibility information.")

        # Get firmware info
        model_firmware = {}
        if firmware_col == "None":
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

        # Generate output
        output_rows = []

        for (model, manufacturer_name), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
            specs = db.get(model, {})
            compatibility = self.get_compatibility_status(specs)
            firmware = model_firmware.get((model, manufacturer_name), "")

            additional_notes = ""
            verkada_hcl = specs.get("verkada_hcl", {})
            if not verkada_hcl.get("listed"):
                onvif_profile = specs.get("onvif_profile")
                if self.should_add_onvif_note(onvif_profile):
                    additional_notes = "ONVIF listed in datasheet but profile unspecified"

            row = {
                "Manufacturer": manufacturer_name,
                "Model": model,
                "Compatibility": compatibility,
                "": "",
                "Firmware": firmware,
                " ": "",
                "Count": count,
                "Additional Notes": additional_notes,
            }
            output_rows.append(row)

        # Write output
        output_file = input_csv.parent / f"{input_csv.stem}-ccq-form{input_csv.suffix}"
        fieldnames = ["Manufacturer", "Model", "", "Compatibility", "Firmware", " ", "Count", "Additional Notes"]

        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(output_rows)

        print(f"Successfully wrote {len(output_rows)} rows to {output_file}")
        return output_file

    # ========================================================================
    # Research Sheet Generation Methods
    # ========================================================================

    def get_lens_type(self, is_varifocal) -> str:
        """Convert boolean varifocal to string description."""
        if is_varifocal is True:
            return "varifocal"
        elif is_varifocal is False:
            return "fixed"
        return ""

    def generate_research_sheet(self, input_csv: Path) -> Path:
        """
        Generate research sheet from stream sheet CSV with deduplication.

        Args:
            input_csv: Path to input CSV file

        Returns:
            Path to generated output file
        """
        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self.read_csv_headers(input_csv)

        ip_col = self.auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        model_col = self.select_column_with_fzf(headers, "Select Models Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_col = self.select_column_with_fzf(headers, "Select Manufacturer Column: ", input_csv)
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self.select_column_with_fzf(headers, "Select IP Address Column: ", input_csv)
            if not ip_col:
                print("No IP address column selected. Exiting.")
                sys.exit(1)

        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        model_counts = calculate_model_counts(rows, model_col, manufacturer_col, ip_col)

        if not model_counts:
            print("No valid camera models found after deduplication.")
            sys.exit(1)

        # Determine manufacturer
        manufacturers = {manufacturer for (model, manufacturer), count in model_counts.items()}

        if len(manufacturers) == 1:
            manufacturer = next(iter(manufacturers))
            print(f"Detected manufacturer: {manufacturer}")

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
            manufacturer_options = list(manufacturers) + ["Choose from camdb"]

            selected_manufacturer = iterfzf(
                manufacturer_options,
                prompt="Multiple manufacturers detected. Select data source: "
            )

            if not selected_manufacturer:
                print("No manufacturer selected. Exiting.")
                sys.exit(1)

            if selected_manufacturer == "Choose from camdb":
                print("Choose from camdb functionality not yet implemented.")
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

        yaml_file = self.data_dir / f"{yaml_name}.yml"
        db = self.load_yaml_db(yaml_file)

        if not db:
            print(f"Warning: No data found in {yaml_file}. Proceeding with blank technical specifications.")

        output_rows = []

        for (model, manufacturer), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
            specs = db.get(model, {})

            lens_type = self.get_lens_type(specs.get("varifocal"))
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

        output_file = input_csv.parent / f"{input_csv.stem}-output{input_csv.suffix}"
        fieldnames = ["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent"]

        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(output_rows)

        print(f"Successfully wrote {len(output_rows)} rows to {output_file}")
        return output_file

    def generate_research_sheet_one_manufacturer(self, input_csv: Path) -> Path:
        """
        Generate research sheet for one manufacturer from CSV with counts.

        Args:
            input_csv: Path to input CSV file

        Returns:
            Path to generated output file
        """
        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
        os.environ["FZF_DEFAULT_OPTS"] = f"{current_opts} --layout=reverse --preview-window=down:80%"

        headers = self.read_csv_headers(input_csv)

        # Create table preview script
        csv_path = input_csv.resolve()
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

        fzf_kwargs = {"preview": col_preview_cmd}

        model_col = iterfzf(headers, prompt="Select the column containing Camera Models: ", **fzf_kwargs)
        if not model_col:
            print("No column selected. Exiting.")
            sys.exit(1)

        count_col = iterfzf(headers, prompt="Select the column containing Counts: ", **fzf_kwargs)
        if not count_col:
            print("No count column selected. Exiting.")
            sys.exit(1)

        # Parse CSV and count
        model_counts = Counter()
        with open(input_csv, "r", encoding="utf-8-sig") as f:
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

        # Select manufacturer YAML file
        yaml_files = [
            f for f in self.data_dir.iterdir()
            if f.is_file() and f.suffix == ".yml" and "meta" not in f.parts
        ]

        if not yaml_files:
            print(f"No YAML files found in {self.data_dir}.")
            sys.exit(1)

        file_choices = {f.stem: f for f in yaml_files}

        selected_name = iterfzf(
            list(file_choices.keys()),
            prompt="Select Manufacturer: ",
            preview=col_preview_cmd
        )

        if not selected_name:
            print("No manufacturer selected. Exiting.")
            sys.exit(1)

        selected_file = file_choices[selected_name]

        # Load data and process
        db = self.load_yaml_db(selected_file)
        output_rows = []

        for model, count in model_counts.most_common():
            specs = db.get(model, {})

            row = {
                "Model": model,
                "Count": count,
                "Lens Type": self.get_lens_type(specs.get("varifocal")),
                "Environment": specs.get("environment", ""),
                "Form Factor": specs.get("form_factor", ""),
                "Resolution": specs.get("resolution", ""),
                "Verkada Equivalent": get_verkada_equivalent(
                    resolution=specs.get("resolution", ""),
                    environment=specs.get("environment", ""),
                    form_factor=specs.get("form_factor", ""),
                    lens_type=self.get_lens_type(specs.get("varifocal"))
                ),
            }
            output_rows.append(row)

        output_file = input_csv.parent / f"{input_csv.stem}-output{input_csv.suffix}"
        fieldnames = ["Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent"]

        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(output_rows)

        print(f"Successfully wrote {len(output_rows)} rows to {output_file}")
        return output_file
