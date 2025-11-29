#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "pyyaml",
# ]
# ///
"""
Verkada Equivalent Matcher Module

This module provides functionality to match third-party security camera models
with their Verkada equivalents based on technical specifications.

Can be used as:
1. A standalone CLI tool to add Verkada Equivalent column to existing CSV files
2. An importable library for integration with other scripts
"""

import argparse
import csv
import sys
from pathlib import Path
from typing import Optional

import yaml


# ============================================================================
# Resolution Parser
# ============================================================================

def parse_resolution(resolution_str: str) -> Optional[float]:
    """
    Parse resolution string into numeric megapixels.

    Args:
        resolution_str: Resolution as string (e.g., "2MP", "8MP", "5MP")

    Returns:
        Float representing megapixels, or None if unparseable

    Examples:
        "2MP" → 2.0
        "8MP" → 8.0
        "4K" → None (prints warning)
        "invalid" → None
    """
    if not resolution_str:
        return None

    # Strip whitespace and convert to uppercase for case-insensitive matching
    resolution_str = resolution_str.strip().upper()

    # Check if it ends with "MP"
    if resolution_str.endswith("MP"):
        try:
            # Extract the numeric part
            numeric_part = resolution_str[:-2].strip()
            return float(numeric_part)
        except ValueError:
            return None

    # Non-megapixel format - print warning
    print(f"Warning: Resolution '{resolution_str}' is not in megapixel format (e.g., '2MP', '8MP')",
          file=sys.stderr)
    return None


# ============================================================================
# Verkada Database Loader
# ============================================================================

def load_verkada_db(data_dir: Optional[Path] = None) -> dict:
    """
    Load Verkada camera database from YAML file.

    Args:
        data_dir: Path to data directory (defaults to ~/code/camdb/data)

    Returns:
        Dictionary mapping model names to full specifications

    Raises:
        FileNotFoundError: If verkada.yml doesn't exist
        yaml.YAMLError: If YAML is malformed
    """
    if data_dir is None:
        data_dir = Path.home() / "code" / "camdb" / "data"

    verkada_file = data_dir / "verkada.yml"

    if not verkada_file.exists():
        raise FileNotFoundError(
            f"Verkada database file not found at {verkada_file}. "
            f"Please check that the data directory exists and contains verkada.yml"
        )

    try:
        with open(verkada_file, "r") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise yaml.YAMLError(
            f"Failed to parse Verkada YAML file at {verkada_file}. "
            f"The file may be corrupted or malformed: {e}"
        )

    # Create lookup dictionary indexed by model name
    lookup = {}
    if data:
        for entry in data:
            model = entry.get("model")
            if model:
                lookup[model] = entry

    return lookup


# ============================================================================
# Database Query Function
# ============================================================================

def find_verkada_match(verkada_db: dict, criteria: dict) -> str:
    """
    Find first Verkada model matching all specified criteria.

    Args:
        verkada_db: Dictionary mapping model names to specifications
        criteria: Dictionary of field-value pairs to match
                 (e.g., {"resolution": "5MP", "environment": "outdoor", "varifocal": True})

    Returns:
        Model name of first matching Verkada camera, or empty string if no match

    Examples:
        criteria = {"resolution": "5MP", "environment": "outdoor", "varifocal": True}
        → Returns "CD53-E" (if it matches all criteria)

        criteria = {"resolution": "8MP"}
        → Returns first 8MP Verkada model found
    """
    for model_name, specs in verkada_db.items():
        # Check if all criteria match
        all_match = True
        for field, expected_value in criteria.items():
            actual_value = specs.get(field)

            # Handle string comparison (case-insensitive)
            if isinstance(expected_value, str) and isinstance(actual_value, str):
                if expected_value.lower() != actual_value.lower():
                    all_match = False
                    break
            # Handle boolean and other types (exact match)
            elif actual_value != expected_value:
                all_match = False
                break

        if all_match:
            return model_name

    # No match found
    return ""


# ============================================================================
# Matching Rules Engine
# ============================================================================

# To add a new matching rule:
# 1. Add a dictionary to MATCHING_RULES with:
#    - "name": A descriptive name for the rule
#    - "input_conditions": List of lambda functions that check the input camera specs
#    - "verkada_criteria": Dictionary of field-value pairs to match in Verkada database
# 2. Rule matching must not overlap. The script will error otherwise
#
# Example:
#   {
#       "name": "outdoor_multisensor_8mp",
#       "input_conditions": [
#           lambda specs: specs.get("Environment", "").lower() == "outdoor",
#           lambda specs: "multisensor" in specs.get("Form Factor", "").lower(),
#           lambda specs: check_resolution_gt(specs, 5.0),
#       ],
#       "verkada_criteria": {
#           "environment": "outdoor",
#           "form_factor": "4 lens multisensor",
#           "resolution": "8MP",
#       }
#   }


def check_resolution_lte(specs: dict, threshold: float) -> bool:
    """Check if resolution is less than or equal to threshold."""
    resolution_str = specs.get("Resolution", "")
    resolution = parse_resolution(resolution_str)
    return resolution is not None and resolution <= threshold


def check_resolution_gt(specs: dict, threshold: float) -> bool:
    """Check if resolution is greater than threshold."""
    resolution_str = specs.get("Resolution", "")
    resolution = parse_resolution(resolution_str)
    return resolution is not None and resolution > threshold


# Matching rules in new declarative format
# More specific rules first, then general fallback rules
# IMPORTANT: Rules must be mutually exclusive - only one rule should match any given camera
MATCHING_RULES = [
    {
        "name": "outdoor_dome_5mp_varifocal",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_lte(specs, 5.0),
            lambda specs: specs.get("Environment", "").lower() == "outdoor",
            lambda specs: specs.get("Lens Type", "").lower() == "varifocal",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "5MP",
            "environment": "outdoor",
            "varifocal": True,
        }
    },
    {
        "name": "indoor_dome_5mp_varifocal",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_lte(specs, 5.0),
            lambda specs: specs.get("Environment", "").lower() == "indoor",
            lambda specs: specs.get("Lens Type", "").lower() == "varifocal",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "5MP",
            "environment": "indoor",
            "varifocal": True,
        }
    },
    {
        "name": "outdoor_dome_5mp_fixed",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_lte(specs, 5.0),
            lambda specs: specs.get("Environment", "").lower() == "outdoor",
            lambda specs: specs.get("Lens Type", "").lower() != "varifocal",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "5MP",
            "environment": "outdoor",
            "varifocal": False,
        }
    },
    {
        "name": "indoor_dome_5mp_fixed",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_lte(specs, 5.0),
            lambda specs: specs.get("Environment", "").lower() == "indoor",
            lambda specs: specs.get("Lens Type", "").lower() != "varifocal",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "5MP",
            "environment": "indoor",
            "varifocal": False,
        }
    },
    {
        "name": "outdoor_dome_8mp",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_gt(specs, 5.0),
            lambda specs: check_resolution_lte(specs, 8.3),
            lambda specs: specs.get("Environment", "").lower() == "outdoor",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "8MP",
            "environment": "outdoor",
        }
    },
    {
        "name": "indoor_dome_8mp",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "dome",
            lambda specs: check_resolution_gt(specs, 5.0),
            lambda specs: check_resolution_lte(specs, 8.3),
            lambda specs: specs.get("Environment", "").lower() == "indoor",
        ],
        "verkada_criteria": {
            "form_factor": "dome",
            "resolution": "8MP",
            "environment": "indoor",
        }
    },
    {
        "name": "5mp_2_lens_multisensor",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "2 lens multisensor",
            lambda specs: check_resolution_lte(specs, 5.0),
        ],
        "verkada_criteria": {
            "form_factor": "2 lens multisensor",
            "resolution": "5MP",
        }
    },
    {
        "name": "5mp_4_lens_multisensor",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "4 lens multisensor",
            lambda specs: check_resolution_lte(specs, 5.0),
        ],
        "verkada_criteria": {
            "form_factor": "4 lens multisensor",
            "resolution": "5MP",
        }
    },
    {
        "name": "8mp_4_lens_multisensor",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "4 lens multisensor",
            lambda specs: check_resolution_lte(specs, 8.3),
            lambda specs: check_resolution_gt(specs, 5.0),
        ],
        "verkada_criteria": {
            "form_factor": "4 lens multisensor",
            "resolution": "8MP",
        }
    },
    {
        "name": "fisheye",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "fisheye",
        ],
        "verkada_criteria": {
            "form_factor": "fisheye",
        }
    },
    {
        "name": "5mp_bullet",
        "input_conditions": [
            lambda specs: specs.get("Form Factor", "").lower() == "bullet",
            lambda specs: check_resolution_lte(specs, 5.0),
        ],
        "verkada_criteria": {
            "form_factor": "bullet",
            "resolution": "5MP",
        }
    },
]


def match_verkada_equivalent(camera_specs: dict, verkada_db: Optional[dict] = None) -> str:
    """
    Determine Verkada equivalent based on camera specifications.

    Args:
        camera_specs: Dictionary containing camera specifications
                     (keys: Model, Count, Lens Type, Environment, Form Factor, Resolution)
        verkada_db: Dictionary mapping Verkada model names to specifications
                   (if None, will be loaded automatically)

    Returns:
        Verkada model name (e.g., "CD43", "CD53-E", "CD63") or empty string if no match

    Raises:
        SystemExit: If multiple matching rules are found (exits with status code 1)
    """
    # Load Verkada database if not provided
    if verkada_db is None:
        try:
            verkada_db = load_verkada_db()
        except Exception:
            # If database can't be loaded, return empty string
            return ""

    # Evaluate all rules and collect matches
    matching_rules = []

    for rule in MATCHING_RULES:
        try:
            # Check if all input conditions are satisfied
            all_conditions_met = all(
                condition(camera_specs)
                for condition in rule["input_conditions"]
            )

            if all_conditions_met:
                # Query Verkada database with the criteria
                verkada_model = find_verkada_match(verkada_db, rule["verkada_criteria"])
                if verkada_model:
                    matching_rules.append({
                        "name": rule["name"],
                        "model": verkada_model
                    })
        except Exception:
            # If a rule fails, continue to next rule
            continue

    # Check for multiple matches
    if len(matching_rules) > 1:
        rule_names = [r["name"] for r in matching_rules]
        print(f"Error: Multiple matching rules found for camera specification:", file=sys.stderr)
        print(f"  Camera: {camera_specs}", file=sys.stderr)
        print(f"  Matching rules: {', '.join(rule_names)}", file=sys.stderr)
        print(f"  Please refine the matching rules to ensure only one rule matches.", file=sys.stderr)
        sys.exit(1)

    # Return the single match or empty string
    if len(matching_rules) == 1:
        return matching_rules[0]["model"]

    # No match found
    return ""


# ============================================================================
# Integration Function
# ============================================================================

# Cache for Verkada database to avoid reloading on every call
_verkada_db_cache = None


def get_verkada_equivalent(
    resolution: str,
    environment: str = "",
    form_factor: str = "",
    lens_type: str = ""
) -> str:
    """
    Get Verkada equivalent for a single camera specification.

    This is the primary function used by the CSV generator script.

    Args:
        resolution: Camera resolution (e.g., "2MP", "8MP", "4K")
        environment: Indoor/outdoor (optional, for future rules)
        form_factor: Camera form factor (optional, for future rules)
        lens_type: Fixed/varifocal (optional, for future rules)

    Returns:
        Verkada model name or empty string
    """
    global _verkada_db_cache

    # Load database once and cache it
    if _verkada_db_cache is None:
        try:
            _verkada_db_cache = load_verkada_db()
        except Exception:
            # If database can't be loaded, return empty string
            return ""

    camera_specs = {
        "Resolution": resolution,
        "Environment": environment,
        "Form Factor": form_factor,
        "Lens Type": lens_type,
    }

    return match_verkada_equivalent(camera_specs, _verkada_db_cache)


# ============================================================================
# CSV Processor
# ============================================================================

def add_verkada_equivalents(
    input_csv: Path,
    output_csv: Optional[Path] = None
) -> Path:
    """
    Add Verkada Equivalent column to existing CSV file.

    Args:
        input_csv: Path to input CSV file
        output_csv: Path for output file (defaults to input_csv.stem + "-verkada.csv")

    Returns:
        Path to the created output file

    Raises:
        FileNotFoundError: If input CSV doesn't exist
        ValueError: If CSV is malformed or missing required columns
    """
    if not input_csv.exists():
        raise FileNotFoundError(f"Input CSV file not found: {input_csv}")

    # Load Verkada database once at the start
    try:
        verkada_db = load_verkada_db()
    except Exception:
        # If database can't be loaded, proceed without matching
        verkada_db = {}

    # Generate output filename if not provided
    if output_csv is None:
        output_csv = input_csv.parent / f"{input_csv.stem}-verkada-equivalents{input_csv.suffix}"

    # Read input CSV
    try:
        with open(input_csv, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames

            if not fieldnames:
                # Empty CSV - just create output with Verkada Equivalent column
                with open(output_csv, "w", newline="", encoding="utf-8") as out_f:
                    writer = csv.DictWriter(out_f, fieldnames=["Verkada Equivalent"])
                    writer.writeheader()
                return output_csv

            # Read all rows
            rows = list(reader)
    except Exception as e:
        raise ValueError(f"Failed to read CSV file: {e}")

    # Add Verkada Equivalent column to fieldnames
    new_fieldnames = list(fieldnames) + ["Verkada Equivalent"]

    # Process each row and add Verkada Equivalent
    for row in rows:
        camera_specs = {
            "Model": row.get("Model", ""),
            "Count": row.get("Count", ""),
            "Lens Type": row.get("Lens Type", ""),
            "Environment": row.get("Environment", ""),
            "Form Factor": row.get("Form Factor", ""),
            "Resolution": row.get("Resolution", ""),
        }

        row["Verkada Equivalent"] = match_verkada_equivalent(camera_specs, verkada_db)

    # Write output CSV
    with open(output_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=new_fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    return output_csv


# ============================================================================
# CLI Entry Point
# ============================================================================

def main():
    """CLI entry point for standalone execution."""
    parser = argparse.ArgumentParser(
        description="Add Verkada Equivalent column to camera specification CSV"
    )
    parser.add_argument(
        "input_csv",
        type=Path,
        help="Path to input CSV file"
    )
    parser.add_argument(
        "-o", "--output",
        type=Path,
        help="Path for output CSV file (default: input-verkada-equivalents.csv)"
    )

    args = parser.parse_args()

    if not args.input_csv.exists():
        print(f"Error: Input file '{args.input_csv}' does not exist.", file=sys.stderr)
        sys.exit(1)

    try:
        output_file = add_verkada_equivalents(args.input_csv, args.output)
        print(f"Successfully wrote output to {output_file}")
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
