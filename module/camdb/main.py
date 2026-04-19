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

from iterfzf import iterfzf

from meta_db.mongo_db import (
    load_model_set as _load_model_set,
    load_entries as _load_entries,
    save_entries as _save_entries,
    load_as_lookup as _load_as_lookup,
    get_all_manufacturers,
)
from meta_db.manufacturer_map import load_mappings, map_to_yaml_name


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
        if data_dir is None:
            code_dir = Path(os.environ.get("CODE"))
            data_dir = Path(code_dir) / "camdb" / "data"

        self.data_dir = Path(data_dir)
        self._alt_names_cache = None
        self._verkada_db_cache = None

    # ========================================================================
    # Database Utility Methods (MongoDB-backed)
    # ========================================================================

    def _load_models(self, manufacturer: str) -> set:
        return _load_model_set(manufacturer)

    def _load_file(self, manufacturer: str) -> list:
        return _load_entries(manufacturer)

    def _save_file(self, manufacturer: str, data: list) -> None:
        _save_entries(manufacturer, data)

    def _load_db(self, manufacturer: str) -> dict:
        return _load_as_lookup(manufacturer)

    # ========================================================================
    # CSV Utility Methods
    # ========================================================================

    def _deduplicate_by_ip(
        self,
        rows: List[Dict],
        model_col: str,
        manufacturer_col: str,
        ip_col: str,
        accept_duplicate_ips: bool = False,
    ) -> Dict[Tuple[str, str], int]:
        ip_groups = defaultdict(list)

        for row in rows:
            ip = row.get(ip_col, "").strip()
            if ip:
                ip_groups[ip].append(row)

        deduplicated = {}
        for ip, group in ip_groups.items():
            if len(group) == 1:
                row = group[0]
                model = row.get(model_col, "").strip()
                manufacturer = row.get(manufacturer_col, "").strip()
                if model and manufacturer:
                    key = (model, manufacturer)
                    deduplicated[key] = deduplicated.get(key, 0) + 1
            else:
                models = {row.get(model_col, "").strip() for row in group}
                manufacturers = {row.get(manufacturer_col, "").strip() for row in group}

                models.discard("")
                manufacturers.discard("")

                if len(models) > 1 or len(manufacturers) > 1:
                    for row in group:
                        model = row.get(model_col, "").strip()
                        manufacturer = row.get(manufacturer_col, "").strip()
                        if model and manufacturer:
                            key = (model, manufacturer)
                            deduplicated[key] = deduplicated.get(key, 0) + 1
                else:
                    if models and manufacturers:
                        model = next(iter(models))
                        manufacturer = next(iter(manufacturers))
                        key = (model, manufacturer)
                        deduplicated[key] = deduplicated.get(key, 0) + len(group)

        return deduplicated

    def _calculate_model_counts(
        self,
        rows: List[Dict],
        model_col: str,
        manufacturer_col: str,
        ip_col: str,
        accept_duplicate_ips: bool = False,
    ) -> Dict[Tuple[str, str], int]:
        return self._deduplicate_by_ip(
            rows, model_col, manufacturer_col, ip_col, accept_duplicate_ips
        )

    def _get_verkada_equivalent(
        self,
        resolution: str,
        environment: str = "",
        form_factor: str = "",
        lens_type: str = "",
    ) -> str:
        if self._verkada_db_cache is None:
            try:
                self._verkada_db_cache = _load_entries("verkada")
            except Exception as e:
                print(f"Error loading Verkada database: {e}")
                self._verkada_db_cache = []

        resolution_mp = self._parse_resolution(resolution)
        if resolution_mp is None:
            return ""

        candidates = []
        for verkada_camera in self._verkada_db_cache:
            verkada_resolution = verkada_camera.get("resolution", "")
            verkada_mp = self._parse_resolution(verkada_resolution)

            if verkada_mp is not None and abs(verkada_mp - resolution_mp) < 0.1:
                candidates.append(verkada_camera)

        if candidates:
            return candidates[0].get("model", "")
        return ""

    def _parse_resolution(self, resolution_str: str) -> Optional[float]:
        if not resolution_str:
            return None

        resolution_str = resolution_str.strip().upper()

        if resolution_str.endswith("MP"):
            try:
                return float(resolution_str[:-2])
            except ValueError:
                return None

        if resolution_str == "4K":
            return 8.0

        return None

    def _read_csv_headers(self, csv_path: Path) -> List[str]:
        try:
            with open(csv_path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                return next(reader)
        except StopIteration:
            print("Error: CSV file is empty.")
            sys.exit(1)

    def _create_preview_command(self, csv_path: Path) -> str:
        script_path = Path(__file__).parent / "csv_preview.py"
        csv_path_resolved = csv_path.resolve()
        return f"python3 {script_path} {{}} {csv_path_resolved}"

    def _select_column_with_fzf(
        self, headers: List[str], prompt: str, csv_path: Path
    ) -> Optional[str]:
        current_opts = os.environ.get("FZF_DEFAULT_OPTS", "")
        os.environ["FZF_DEFAULT_OPTS"] = (
            f"{current_opts} --layout=reverse --preview-window=right:40%"
        )

        preview_command = self._create_preview_command(csv_path)

        return iterfzf(headers, prompt=prompt, preview=preview_command)

    def _auto_detect_ip_column(self, headers: List[str]) -> Optional[str]:
        for header in headers:
            if header.lower() == "ip address":
                return header
        return None

    # ========================================================================
    # Manufacturer Mapping Methods
    # ========================================================================

    def _load_alternate_manufacturer_names(self) -> dict:
        if self._alt_names_cache is not None:
            return self._alt_names_cache

        mappings = load_mappings(self.data_dir)
        self._alt_names_cache = mappings
        return self._alt_names_cache

    def _build_manufacturer_mapping(self) -> dict:
        return load_mappings(self.data_dir)

    def _map_manufacturer(self, manufacturer: str) -> Optional[str]:
        mappings = self._load_alternate_manufacturer_names()
        return mappings.get(manufacturer.lower())

    # ========================================================================
    # HCL Update Method
    # ========================================================================

    def _normalize_manufacturer_name(self, name: str) -> str:
        name = name.strip().lower()
        mappings = self._load_alternate_manufacturer_names()
        if name in mappings:
            return mappings[name]
        return name

    def _normalize_model_name(self, model: str) -> str:
        model = model.strip()
        prefixes_to_remove = ["VIVOTEK ", "AXIS "]
        model_normalized = model
        for prefix in prefixes_to_remove:
            if model_normalized.startswith(prefix):
                model_normalized = model_normalized[len(prefix) :]
                break
        return model_normalized.strip()

    def _load_verkada_hcl_csv(self, csv_path: Path) -> Dict[str, List[Dict]]:
        hcl_data = {}

        with open(csv_path, "r", encoding="utf-8") as f:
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
                manufacturer = row["Manufacturer"].strip()
                model = row["Model Name"].strip()
                firmware = row["Minimum Firmware Supported"].strip()
                notes = row["Notes"].strip()

                if not manufacturer or not model:
                    continue

                normalized_mfg = self._normalize_manufacturer_name(manufacturer)

                if normalized_mfg not in hcl_data:
                    hcl_data[normalized_mfg] = []

                hcl_data[normalized_mfg].append(
                    {
                        "original_manufacturer": manufacturer,
                        "original_model": model,
                        "normalized_model": self._normalize_model_name(model),
                        "firmware": firmware if firmware else None,
                        "notes": notes if notes else None,
                    }
                )

        return hcl_data

    def _find_model_match(
        self, yaml_model: str, hcl_models: List[Dict]
    ) -> Optional[Dict]:
        yaml_normalized = self._normalize_model_name(yaml_model)

        for hcl_model in hcl_models:
            if yaml_model.lower() == hcl_model["original_model"].lower():
                return hcl_model

            if yaml_normalized.lower() == hcl_model["normalized_model"].lower():
                return hcl_model

            if (
                yaml_normalized.lower() in hcl_model["normalized_model"].lower()
                or hcl_model["normalized_model"].lower() in yaml_normalized.lower()
            ):
                return hcl_model

        return None

    def _update_camera_with_hcl(self, camera: Dict, hcl_match: Optional[Dict]) -> None:
        if hcl_match:
            verkada_hcl = {"listed": True}

            if hcl_match["notes"] and "RTSP support only" in hcl_match["notes"]:
                verkada_hcl["rtsp_only"] = True

            if hcl_match["notes"]:
                verkada_hcl["notes"] = hcl_match["notes"].rstrip()

            if hcl_match["firmware"]:
                verkada_hcl["minimum_firmware_version"] = hcl_match["firmware"]

            camera["verkada_hcl"] = verkada_hcl
        else:
            camera["verkada_hcl"] = {"listed": False}

    def update_db_from_hcl(
        self, hcl_csv_path: Optional[Path] = None
    ) -> Tuple[int, int]:
        if hcl_csv_path is None:
            code_dir = Path(os.environ.get("CODE"))
            hcl_csv_path = code_dir / "camdb" / "working_files" / "verkada_hcl.csv"

        if not hcl_csv_path.exists():
            print(f"Error: HCL CSV file not found at {hcl_csv_path}")
            return (0, 0)

        print("Loading Verkada HCL data...")
        try:
            hcl_data = self._load_verkada_hcl_csv(hcl_csv_path)
            print(f"Loaded HCL data for {len(hcl_data)} manufacturers")

            for mfg, models in hcl_data.items():
                print(f"  {mfg}: {len(models)} models")

        except Exception as e:
            print(f"Error loading CSV: {e}")
            return (0, 0)

        print("\nProcessing manufacturers...")

        total_matched = 0
        total_cameras = 0

        for manufacturer in get_all_manufacturers():
            if manufacturer == "verkada":
                continue

            try:
                print(f"Processing {manufacturer}...")
                cameras = self._load_file(manufacturer)
                manufacturer_hcl = hcl_data.get(manufacturer, [])

                matched_count = 0
                total_count = len(cameras)

                for camera in cameras:
                    model = camera.get("model", "")
                    if not model:
                        continue

                    hcl_match = self._find_model_match(model, manufacturer_hcl)
                    self._update_camera_with_hcl(camera, hcl_match)

                    if hcl_match:
                        matched_count += 1
                        print(f"  Matched: {model} -> {hcl_match['original_model']}")
                    else:
                        print(f"  Not found: {model}")

                self._save_file(manufacturer, cameras)

                total_matched += matched_count
                total_cameras += total_count
                print(
                    f"  {manufacturer}: {matched_count}/{total_count} cameras matched"
                )

            except Exception as e:
                print(f"Error processing {manufacturer}: {e}")

        print(f"\nSummary:")
        print(f"Total cameras processed: {total_cameras}")
        print(f"Total HCL matches found: {total_matched}")

        if total_cameras > 0:
            print(f"Match rate: {total_matched / total_cameras * 100:.1f}%")

        return (total_matched, total_cameras)

    # ========================================================================
    # Merge Missing Models Method
    # ========================================================================

    def merge_missing_models(self, input_csv) -> Dict[str, List[str]]:
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        manufacturer_col = self._select_column_with_fzf(
            headers, "Select Manufacturer Column: ", input_csv
        )
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        model_col = self._select_column_with_fzf(
            headers, "Select Model Column: ", input_csv
        )
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        manufacturers = set()
        for row in rows:
            manufacturer = row.get(manufacturer_col, "").strip()
            if manufacturer:
                manufacturers.add(manufacturer)

        manufacturer_mapping = self._build_manufacturer_mapping()

        all_missing = {}
        manufacturers_to_update = {}

        for manufacturer in sorted(manufacturers):
            manufacturer_key = manufacturer_mapping.get(manufacturer)
            if not manufacturer_key:
                manufacturer_key = manufacturer_mapping.get(manufacturer.lower())
                if not manufacturer_key:
                    print(
                        f"Warning: Unknown manufacturer '{manufacturer}', skipping..."
                    )
                    continue

            db_models = self._load_models(manufacturer_key)

            csv_models = set()
            for row in rows:
                if row.get(manufacturer_col, "").strip() == manufacturer:
                    model = row.get(model_col, "").strip()
                    if model:
                        csv_models.add(model)

            missing = csv_models - db_models
            if missing:
                all_missing[manufacturer] = sorted(missing)
                manufacturers_to_update[manufacturer] = (
                    manufacturer_key,
                    sorted(missing),
                )

        if all_missing:
            total_missing = sum(len(models) for models in all_missing.values())
            print(f"\nFound {total_missing} missing models:\n")

            for manufacturer, models in all_missing.items():
                print(f"{manufacturer} ({len(models)} models):")
                for model in models:
                    print(f"  - {model}")
                print()

            print("Adding missing models to database...")
            for manufacturer, (
                manufacturer_key,
                models,
            ) in manufacturers_to_update.items():
                print(f"  Adding {len(models)} new models for {manufacturer}...")

                existing_data = self._load_file(manufacturer_key)

                proper_manufacturer_name = manufacturer
                if existing_data:
                    proper_manufacturer_name = existing_data[0].get(
                        "manufacturer", manufacturer_key
                    )

                for model in models:
                    new_entry = {
                        "manufacturer": proper_manufacturer_name,
                        "model": model,
                    }
                    existing_data.append(new_entry)

                self._save_file(manufacturer_key, existing_data)
                print(f"    Added {len(models)} models for {manufacturer}")

            print("\nMissing models added successfully.")

            print("\nUpdating HCL data for newly added models...")
            self.update_db_from_hcl()

        else:
            print("\nNo missing models found. All CSV models are in the database.")

        return all_missing

    # ========================================================================
    # CCQ Form Generation Method
    # ========================================================================

    def _get_compatibility_status(self, specs: dict) -> str:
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

    def _should_add_onvif_note(self, onvif_profile) -> bool:
        if isinstance(onvif_profile, str) and onvif_profile.lower() == "unspecified":
            return True
        return False

    def generate_ccq_form(self, input_csv, accept_duplicate_ips: bool = False) -> Path:
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        ip_col = self._auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        model_col = self._select_column_with_fzf(
            headers, "Select Models Column: ", input_csv
        )
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_options = headers + ["Custom (enter your own)"]
        manufacturer_col = self._select_column_with_fzf(
            manufacturer_options, "Select Manufacturer Column: ", input_csv
        )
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
        firmware_col = self._select_column_with_fzf(
            firmware_options, "Select Firmware Column: ", input_csv
        )
        if not firmware_col:
            print("No firmware column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self._select_column_with_fzf(
                headers, "Select IP Address Column: ", input_csv
            )
            if not ip_col:
                print("No IP address column selected. Exiting.")
                sys.exit(1)

        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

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
                accept_duplicate_ips=accept_duplicate_ips,
            )
        else:
            model_counts = self._calculate_model_counts(
                rows,
                model_col,
                manufacturer_col,
                ip_col,
                accept_duplicate_ips=accept_duplicate_ips,
            )

        if not model_counts:
            print("No valid camera models found after deduplication.")
            sys.exit(1)

        if custom_manufacturer:
            manufacturers = {custom_manufacturer}
        else:
            manufacturers = {
                manufacturer for (model, manufacturer), count in model_counts.items()
            }

        manufacturer_mapping = self._build_manufacturer_mapping()

        manufacturer_dbs = {}
        for manufacturer in manufacturers:
            manufacturer_key = manufacturer_mapping.get(
                manufacturer, manufacturer.lower()
            )
            db = self._load_db(manufacturer_key)
            manufacturer_dbs[manufacturer] = db

            if not db:
                print(
                    f"Warning: No data found for {manufacturer}. Using blank specifications."
                )
            else:
                print(f"Loaded database for {manufacturer}: {len(db)} models")

        print(
            f"Processing {len(manufacturers)} manufacturers: {', '.join(sorted(manufacturers))}"
        )

        model_firmware = {}
        if firmware_col == "None":
            for (model, manufacturer_name), count in model_counts.items():
                model_firmware[(model, manufacturer_name)] = (
                    "Customer did not provide this information in their VMS export"
                )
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

        output_rows = []

        for (model, manufacturer_name), count in sorted(
            model_counts.items(), key=lambda x: x[1], reverse=True
        ):
            db = manufacturer_dbs.get(manufacturer_name, {})
            specs = db.get(model, {})
            compatibility = self._get_compatibility_status(specs)
            firmware = model_firmware.get((model, manufacturer_name), "")

            additional_notes = ""
            verkada_hcl = specs.get("verkada_hcl", {})
            if not verkada_hcl.get("listed"):
                onvif_profile = specs.get("onvif_profile")
                if self._should_add_onvif_note(onvif_profile):
                    additional_notes = (
                        "ONVIF listed in datasheet but profile unspecified"
                    )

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

        output_file = input_csv.parent / f"{input_csv.stem}-ccq-form{input_csv.suffix}"
        fieldnames = [
            "Manufacturer",
            "Model",
            "",
            "Compatibility",
            "Firmware",
            " ",
            "Count",
            "Additional Notes",
        ]

        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(output_rows)

        print(f"Successfully wrote {len(output_rows)} rows to {output_file}")
        return output_file

    # ========================================================================
    # Research Sheet Generation Methods
    # ========================================================================

    def _get_lens_type(self, is_varifocal) -> str:
        if is_varifocal is True:
            return "varifocal"
        elif is_varifocal is False:
            return "fixed"
        return ""

    def generate_research_sheet(self, input_csv) -> Path:
        if isinstance(input_csv, str):
            input_csv = Path(input_csv)

        if not input_csv.exists():
            print(f"Error: Input file '{input_csv}' does not exist.")
            sys.exit(1)

        headers = self._read_csv_headers(input_csv)

        ip_col = self._auto_detect_ip_column(headers)
        if ip_col:
            print(f"Auto-detected IP Address column: {ip_col}")

        model_col = self._select_column_with_fzf(
            headers, "Select Models Column: ", input_csv
        )
        if not model_col:
            print("No model column selected. Exiting.")
            sys.exit(1)

        manufacturer_col = self._select_column_with_fzf(
            headers, "Select Manufacturer Column: ", input_csv
        )
        if not manufacturer_col:
            print("No manufacturer column selected. Exiting.")
            sys.exit(1)

        if not ip_col:
            ip_col = self._select_column_with_fzf(
                headers, "Select IP Address Column: ", input_csv
            )
            if not ip_col:
                print("No IP address column selected. Exiting.")
                sys.exit(1)

        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        model_counts = self._calculate_model_counts(
            rows, model_col, manufacturer_col, ip_col
        )

        if not model_counts:
            print("No valid camera models found after deduplication.")
            sys.exit(1)

        manufacturers = {
            manufacturer for (model, manufacturer), count in model_counts.items()
        }

        manufacturer_mapping = self._build_manufacturer_mapping()

        manufacturer_dbs = {}
        for manufacturer in manufacturers:
            manufacturer_key = manufacturer_mapping.get(
                manufacturer, manufacturer.lower()
            )
            db = self._load_db(manufacturer_key)
            manufacturer_dbs[manufacturer] = db

            if not db:
                print(
                    f"Warning: No data found for {manufacturer}. Using blank specifications."
                )
            else:
                print(f"Loaded database for {manufacturer}: {len(db)} models")

        print(
            f"Processing {len(manufacturers)} manufacturers: {', '.join(sorted(manufacturers))}"
        )

        output_rows = []

        for (model, manufacturer), count in sorted(
            model_counts.items(), key=lambda x: x[1], reverse=True
        ):
            db = manufacturer_dbs.get(manufacturer, {})
            specs = db.get(model, {})

            lens_type = self._get_lens_type(specs.get("varifocal"))
            environment = specs.get("environment", "")
            form_factor = specs.get("form_factor", "")
            resolution = specs.get("resolution", "")

            verkada_equivalent = self._get_verkada_equivalent(
                resolution=resolution,
                environment=environment,
                form_factor=form_factor,
                lens_type=lens_type,
            )

            row = {
                "Manufacturer": manufacturer,
                "Model": model,
                "Count": count,
                "Lens Type": lens_type,
                "Environment": environment,
                "Form Factor": form_factor,
                "Resolution": resolution,
                "Verkada Equivalent": verkada_equivalent,
            }
            output_rows.append(row)

        output_file = (
            input_csv.parent / f"{input_csv.stem}-research_sheet{input_csv.suffix}"
        )
        fieldnames = [
            "Manufacturer",
            "Model",
            "Count",
            "Lens Type",
            "Environment",
            "Form Factor",
            "Resolution",
            "Verkada Equivalent",
        ]

        with open(output_file, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(output_rows)

        print(f"Successfully wrote {len(output_rows)} rows to {output_file}")
        return output_file
