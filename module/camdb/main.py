"""
CamDB Client - Main camera database management class.

This module provides a unified interface for all camera database operations,
including updating from HCL, merging missing models, and generating various output formats.
"""

import csv
import os
import shlex
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import yaml
from iterfzf import iterfzf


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
            # Default to $CODE/camdb/data
            code_dir = Path(os.environ.get("CODE"))
            data_dir = Path(code_dir) / "camdb" / "data"

        self.data_dir = Path(data_dir)
        self._alt_names_cache = None
        self._verkada_db_cache = None

    # ========================================================================
    # YAML Utility Methods
    # ========================================================================

    def _load_yaml_models(self, yaml_file: Path) -> set:
        """
        Load all possible model names from a YAML file into a set.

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

    def _load_yaml_file(self, yaml_file: Path) -> list:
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

    def _save_yaml_file(self, yaml_file: Path, data: list) -> None:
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
                    sort_keys=False,
                    allow_unicode=True,
                    width=float("inf"),
                    Dumper=yaml.SafeDumper
                )

                f.write(yaml_output)
                if i < len(data) - 1:
                    f.write("\n")

    def _load_yaml_db(self, file_path: Path) -> dict:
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

    def _deduplicate_by_ip(self, rows: List[Dict], model_col: str, manufacturer_col: str, ip_col: str, accept_duplicate_ips: bool = False) -> Dict[Tuple[str, str], int]:
        """
        Groups rows by IP and handles deduplication with conflict detection.

        Args:
            rows: List of dictionaries representing CSV rows
            model_col: Name of the column containing model information
            manufacturer_col: Name of the column containing manufacturer information
            ip_col: Name of the column containing IP address information
            accept_duplicate_ips: If True, count all occurrences even when same IP has different models/manufacturers

        Returns:
            Dictionary mapping (model, manufacturer) tuples to their counts
        """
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
                    if accept_duplicate_ips:
                        # Count all occurrences when duplicates are accepted
                        print(f"Info: Duplicate IP {ip} found with different models/manufacturers - counting all occurrences")
                        for row in group:
                            model = row.get(model_col, "").strip()
                            manufacturer = row.get(manufacturer_col, "").strip()
                            if model and manufacturer:
                                key = (model, manufacturer)
                                deduplicated[key] = deduplicated.get(key, 0) + 1
                    else:
                        print(f"Error: Conflicting data for IP {ip}")
                        print(f"  Models: {models}")
                        print(f"  Manufacturers: {manufacturers}")
                        print("Manual investigation required.")
                        sys.exit(1)
                else:
                    # All rows have same model/manufacturer
                    if models and manufacturers:
                        model = next(iter(models))
                        manufacturer = next(iter(manufacturers))
                        key = (model, manufacturer)
                        deduplicated[key] = deduplicated.get(key, 0) + len(group)

        return deduplicated

    def _calculate_model_counts(self, rows: List[Dict], model_col: str, manufacturer_col: str, ip_col: str, accept_duplicate_ips: bool = False) -> Dict[Tuple[str, str], int]:
        """
        Calculate counts for each unique model by deduplicating based on IP addresses.

        Args:
            rows: List of dictionaries representing CSV rows
            model_col: Name of the column containing model information
            manufacturer_col: Name of the column containing manufacturer information
            ip_col: Name of the column containing IP address information
            accept_duplicate_ips: If True, count all cameras even when IPs are duplicated across different models/manufacturers

        Returns:
            Dictionary mapping (model, manufacturer) tuples to their counts
        """
        return self._deduplicate_by_ip(rows, model_col, manufacturer_col, ip_col, accept_duplicate_ips)

    def _get_verkada_equivalent(self, resolution: str, environment: str = "", form_factor: str = "", lens_type: str = "") -> str:
        """
        Get Verkada equivalent for a single camera specification.

        Args:
            resolution: Camera resolution (e.g., "2MP", "8MP", "4K")
            environment: Indoor/outdoor (optional, for future rules)
            form_factor: Camera form factor (optional, for future rules)
            lens_type: Fixed/varifocal (optional, for future rules)

        Returns:
            Verkada model name or empty string
        """
        # Load Verkada database if not cached
        if self._verkada_db_cache is None:
            try:
                verkada_yaml = self.data_dir / "verkada.yml"
                if verkada_yaml.exists():
                    self._verkada_db_cache = self._load_yaml_file(verkada_yaml)
                else:
                    print(f"Warning: Verkada database {verkada_yaml} not found.")
                    self._verkada_db_cache = []
            except Exception as e:
                print(f"Error loading Verkada database: {e}")
                self._verkada_db_cache = []

        # Parse resolution to numeric megapixels
        resolution_mp = self._parse_resolution(resolution)
        if resolution_mp is None:
            return ""

        # Find matching Verkada cameras
        candidates = []
        for verkada_camera in self._verkada_db_cache:
            verkada_resolution = verkada_camera.get("resolution", "")
            verkada_mp = self._parse_resolution(verkada_resolution)

            if verkada_mp is not None and abs(verkada_mp - resolution_mp) < 0.1:
                candidates.append(verkada_camera)

        # Return first match or empty string
        if candidates:
            return candidates[0].get("model", "")
        return ""

    def _parse_resolution(self, resolution_str: str) -> Optional[float]:
        """
        Parse resolution string into numeric megapixels.

        Args:
            resolution_str: Resolution as string (e.g., "2MP", "8MP", "5MP")

        Returns:
            Float representing megapixels, or None if unparseable
        """
        if not resolution_str:
            return None

        resolution_str = resolution_str.strip().upper()

        if resolution_str.endswith("MP"):
            try:
                return float(resolution_str[:-2])
            except ValueError:
                return None

        # Handle special cases like 4K
        if resolution_str == "4K":
            return 8.0  # 4K is approximately 8MP

        return None

    def _read_csv_headers(self, csv_path: Path) -> List[str]:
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

    def _create_preview_command(self, csv_path: Path) -> str:
        """
        Create a command for fzf column preview using external script.

        Args:
            csv_path: Path to the CSV file

        Returns:
            Command string for fzf preview
        """
        script_path = Path(__file__).parent / "csv_preview.py"
        csv_path_resolved = csv_path.resolve()
        return f"python3 {script_path} {{}} {csv_path_resolved}"

    def _select_column_with_fzf(self, headers: List[str], prompt: str, csv_path: Path) -> Optional[str]:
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

        preview_command = self._create_preview_command(csv_path)

        return iterfzf(headers, prompt=prompt, preview=preview_command)

    def _auto_detect_ip_column(self, headers: List[str]) -> Optional[str]:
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

    def _load_alternate_manufacturer_names(self) -> dict:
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
            data = yaml.safe_load(f) or {}

        self._alt_names_cache = {
            alt_name.lower(): i["name"]
            for i in data.values()
            if i.get("name")
            for alt_name in i.get("alternate_names", [])
        }
        return self._alt_names_cache

    def _build_manufacturer_to_yaml_file_mapping(self) -> dict:
        """
        Build manufacturer-to-yaml mapping from alternate_manufacturer_names.yml.

        Returns:
            Dictionary mapping manufacturer names (including alternates) to YAML filenames
        """
        alt_names_file = self.data_dir / "meta" / "alternate_manufacturer_names.yml"

        if not alt_names_file.exists():
            print(f"Warning: Alternate names file {alt_names_file} not found.")
            return {}

        with open(alt_names_file, "r") as f:
            data = yaml.safe_load(f) or {}

        manufacturer_to_yaml = {}

        for manufacturer_data in data.values():
            if not manufacturer_data.get("name"):
                continue

            yaml_name = manufacturer_data["name"]
            alternate_names = manufacturer_data.get("alternate_names", [])

            # Map all alternate names to the yaml filename
            for alt_name in alternate_names:
                manufacturer_to_yaml[alt_name] = yaml_name
                manufacturer_to_yaml[alt_name.lower()] = yaml_name

        return manufacturer_to_yaml

    def _map_manufacturer_to_yaml(self, manufacturer: str) -> Optional[str]:
        """
        Map manufacturer name to YAML filename.

        Args:
            manufacturer: Manufacturer name

        Returns:
            YAML filename without extension, or None if not found
        """
        alt_names = self._load_alternate_manufacturer_names()
        return alt_names.get(manufacturer.lower())

    # ========================================================================
    # HCL Update Method
    # ========================================================================

    def _normalize_manufacturer_name(self, name: str) -> str:
        """Normalize manufacturer names for comparison."""
        name = name.strip().lower()

        # Get dynamic mappings from alternate_manufacturer_names.yml
        mappings = self._load_alternate_manufacturer_names()

        # Check for exact matches first
        if name in mappings:
            return mappings[name]

        return name

    def _normalize_model_name(self, model: str) -> str:
        """Normalize model names for comparison."""
        model = model.strip()

        # we don't want manufacturer name in the model name field
        # for example: changes AXIS 3301 to 3301
        prefixes_to_remove = [
            "VIVOTEK ", "AXIS "
        ]

        model_normalized = model
        for prefix in prefixes_to_remove:
            if model_normalized.startswith(prefix):
                model_normalized = model_normalized[len(prefix):]
                break

        return model_normalized.strip()

    def _load_verkada_hcl_csv(self, csv_path: Path) -> Dict[str, List[Dict]]:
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

                normalized_mfg = self._normalize_manufacturer_name(manufacturer)

                if normalized_mfg not in hcl_data:
                    hcl_data[normalized_mfg] = []

                hcl_data[normalized_mfg].append({
                    'original_manufacturer': manufacturer,
                    'original_model': model,
                    'normalized_model': self._normalize_model_name(model),
                    'firmware': firmware if firmware else None,
                    'notes': notes if notes else None
                })

        return hcl_data

    def _find_model_match(self, yaml_model: str, hcl_models: List[Dict]) -> Optional[Dict]:
        """Find a matching model in the HCL data."""
        yaml_normalized = self._normalize_model_name(yaml_model)

        for hcl_model in hcl_models:
            if yaml_model.lower() == hcl_model['original_model'].lower():
                return hcl_model

            if yaml_normalized.lower() == hcl_model['normalized_model'].lower():
                return hcl_model

            if (yaml_normalized.lower() in hcl_model['normalized_model'].lower() or
                hcl_model['normalized_model'].lower() in yaml_normalized.lower()):
                return hcl_model

        return None

    def _update_camera_with_hcl(self, camera: Dict, hcl_match: Optional[Dict]) -> None:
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
        if hcl_csv_path is None:
            code_dir = Path(os.environ.get("CODE"))
            hcl_csv_path = code_dir / "camdb" / "working_files" / "Verkada Command Connector Compatibility.csv"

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
            hcl_data = self._load_verkada_hcl_csv(hcl_csv_path)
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
                cameras = self._load_yaml_file(yaml_path)
                manufacturer_hcl = hcl_data.get(manufacturer, [])

                matched_count = 0
                total_count = len(cameras)

                for camera in cameras:
                    model = camera.get('model', '')
                    if not model:
                        continue

                    hcl_match = self._find_model_match(model, manufacturer_hcl)
                    self._update_camera_with_hcl(camera, hcl_match)

                    if hcl_match:
                        matched_count += 1
                        print(f"  Matched: {model} -> {hcl_match['original_model']}")
                    else:
                        print(f"  Not found: {model}")

                self._save_yaml_file(yaml_path, cameras)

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

    def merge_missing_models(self, input_csv) -> Dict[str, List[str]]:
        """
        Find camera models in CSV that aren't in YAML files and add them.

        Args:
            input_csv: Path to input CSV file (string or Path object)

        Returns:
            Dictionary mapping manufacturer names to lists of added models
        """
        # Convert string to Path object if needed
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        # Select columns
        manufacturer_col = self._select_column_with_fzf(headers, "Select Manufacturer Column: ", input_csv)
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        model_col = self._select_column_with_fzf(headers, "Select Model Column: ", input_csv)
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

        # Build manufacturer names to yaml files mapping dynamically
        manufacturer_to_yaml = self._build_manufacturer_to_yaml_file_mapping()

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
            yaml_models = self._load_yaml_models(yaml_file)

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

            # Add missing models
            print("Adding missing models to YAML files...")
            for manufacturer, (yaml_file, models) in yaml_files_to_update.items():
                print(f"  Updating {yaml_file.name} with {len(models)} new models...")

                existing_data = self._load_yaml_file(yaml_file)

                proper_manufacturer_name = manufacturer
                if existing_data:
                    proper_manufacturer_name = existing_data[0].get("manufacturer", manufacturer)

                for model in models:
                    new_entry = {"manufacturer": proper_manufacturer_name, "model": model}
                    existing_data.append(new_entry)

                self._save_yaml_file(yaml_file, existing_data)
                print(f"    Added {len(models)} models for {manufacturer}")

            print("\nMissing models added successfully.")

            # Update HCL data
            print("\nUpdating HCL data for newly added models...")
            self.update_db_from_hcl()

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

    def generate_ccq_form(self, input_csv, accept_duplicate_ips: bool = False) -> Path:
        """
        Generate CCQ form from stream sheet CSV.

        Args:
            input_csv: Path to input CSV file (string or Path object)
            accept_duplicate_ips: If True, accept duplicate IPs with different models

        Returns:
            Path to generated output file
        """
        # Convert string to Path object if needed
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        # Auto-detect IP column
        ip_col = self._auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        # Select columns
        model_col = self._select_column_with_fzf(headers, "Select Models Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_options = headers + ["Custom (enter your own)"]
        manufacturer_col = self._select_column_with_fzf(manufacturer_options, "Select Manufacturer Column: ", input_csv)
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
        firmware_col = self._select_column_with_fzf(firmware_options, "Select Firmware Column: ", input_csv)
        if not firmware_col:
            print("No firmware column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self._select_column_with_fzf(headers, "Select IP Address Column: ", input_csv)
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

            model_counts = self._calculate_model_counts(
                temp_rows,
                model_col,
                "_custom_manufacturer",
                ip_col,
                accept_duplicate_ips=accept_duplicate_ips
            )
        else:
            model_counts = self._calculate_model_counts(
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
        alt_names_lookup = self._load_alternate_manufacturer_names()

        if custom_manufacturer:
            manufacturers = {custom_manufacturer}
        else:
            manufacturers = {manufacturer for (model, manufacturer), count in model_counts.items()}

        if len(manufacturers) == 1:
            manufacturer = next(iter(manufacturers))
            print(f"Using manufacturer: {manufacturer}")

            yaml_name = self._map_manufacturer_to_yaml(manufacturer)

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

            yaml_name = self._map_manufacturer_to_yaml(selected_manufacturer)

            if not yaml_name:
                print(f"Error: Manufacturer '{selected_manufacturer}' not found in alternate_manufacturer_names.yml")
                sys.exit(1)

        # Load YAML database
        yaml_file = self.data_dir / f"{yaml_name}.yml"
        db = self._load_yaml_db(yaml_file)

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

    def generate_research_sheet(self, input_csv) -> Path:
        """
        Generate research sheet from stream sheet CSV with deduplication.

        Args:
            input_csv: Path to input CSV file (string or Path object)

        Returns:
            Path to generated output file
        """
        # Convert string to Path object if needed
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        ip_col = self._auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        model_col = self._select_column_with_fzf(headers, "Select Models Column: ", input_csv)
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_col = self._select_column_with_fzf(headers, "Select Manufacturer Column: ", input_csv)
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self._select_column_with_fzf(headers, "Select IP Address Column: ", input_csv)
            if not ip_col:
                print("No IP address column selected. Exiting.")
                sys.exit(1)

        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        model_counts = self._calculate_model_counts(rows, model_col, manufacturer_col, ip_col)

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
        db = self._load_yaml_db(yaml_file)

        if not db:
            print(f"Warning: No data found in {yaml_file}. Proceeding with blank technical specifications.")

        output_rows = []

        for (model, manufacturer), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
            specs = db.get(model, {})

            lens_type = self.get_lens_type(specs.get("varifocal"))
            environment = specs.get("environment", "")
            form_factor = specs.get("form_factor", "")
            resolution = specs.get("resolution", "")

            verkada_equivalent = self._get_verkada_equivalent(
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
