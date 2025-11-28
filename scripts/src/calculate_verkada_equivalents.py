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
# Matching Rules Engine
# ============================================================================

# To add a new matching rule:
# 1. Define a helper function for your condition (optional)
# 2. Add a tuple to MATCHING_RULES: (rule_name, condition_function, verkada_model)
# Rules are evaluated top-to-bottom, first match wins
#
# Example:
#   def check_outdoor_multisensor(specs: dict) -> bool:
#       return (specs.get("Environment", "").lower() == "outdoor" and
#               "multisensor" in specs.get("Form Factor", "").lower())
#
#   MATCHING_RULES = [
#       ("outdoor_multisensor", check_outdoor_multisensor, "CH52-E"),
#       ("resolution_5mp_or_less", lambda specs: check_resolution_lte(specs, 5.0), "CD43"),
#       ...
#   ]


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


MATCHING_RULES = [
    ("resolution_5mp_or_less", lambda specs: check_resolution_lte(specs, 5.0), "CD43"),
    ("resolution_over_5mp", lambda specs: check_resolution_gt(specs, 5.0), "CD63"),
    # Add more rules here - they will be evaluated in order
]


def match_verkada_equivalent(camera_specs: dict) -> str:
    """
    Determine Verkada equivalent based on camera specifications.

    Args:
        camera_specs: Dictionary containing camera specifications
                     (keys: Model, Count, Lens Type, Environment, Form Factor, Resolution)

    Returns:
        Verkada model name (e.g., "CD43", "CD63") or empty string if no match
    """
    # Evaluate rules in order, return first match
    for rule_name, condition_func, verkada_model in MATCHING_RULES:
        try:
            if condition_func(camera_specs):
                return verkada_model
        except Exception:
            # If a rule fails, continue to next rule
            continue

    # No match found
    return ""


# ============================================================================
# Integration Function
# ============================================================================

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
    camera_specs = {
        "Resolution": resolution,
        "Environment": environment,
        "Form Factor": form_factor,
        "Lens Type": lens_type,
    }

    return match_verkada_equivalent(camera_specs)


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

        row["Verkada Equivalent"] = match_verkada_equivalent(camera_specs)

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
