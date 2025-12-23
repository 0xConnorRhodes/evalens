#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "pyyaml",
# ]
# ///

"""
Extract unique Bosch camera models from cams.csv and create data/bosch.yml.

This script reads cams.csv, finds all rows with Manufacturer="Bosch",
extracts unique model names, and creates a bosch.yml file with entries
for each model. Only manufacturer and model fields are populated; other
fields are left blank for later research.
"""

import csv
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("Error: PyYAML is required. Install it with: uv pip install pyyaml", file=sys.stderr)
    sys.exit(1)


def extract_bosch_models(csv_path: Path) -> list[str]:
    """Extract unique Bosch model names from cams.csv."""
    bosch_models = set()

    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)

        for row in reader:
            manufacturer = row.get("Manufacturer", "").strip()
            if manufacturer.lower() == "bosch":
                model = row.get("Product type", "").strip()
                if model:
                    bosch_models.add(model)

    return sorted(bosch_models)


def create_bosch_yaml(models: list[str]) -> list[dict]:
    """Create YAML entries for Bosch camera models."""
    bosch_cameras = []

    for model in models:
        entry = {
            "manufacturer": "Bosch",
            "model": model,
            # All other fields left blank for later research
        }
        bosch_cameras.append(entry)

    return bosch_cameras


def main() -> None:
    # Define paths
    script_dir = Path(__file__).parent
    project_root = script_dir.parent
    cams_csv = project_root / "cams.csv"
    bosch_yml = project_root / "data" / "bosch.yml"

    # Check if cams.csv exists
    if not cams_csv.exists():
        print(f"Error: {cams_csv} not found", file=sys.stderr)
        sys.exit(1)

    # Extract Bosch models
    print(f"Reading {cams_csv}...")
    bosch_models = extract_bosch_models(cams_csv)
    print(f"Found {len(bosch_models)} unique Bosch camera models")

    # Create YAML entries
    bosch_cameras = create_bosch_yaml(bosch_models)

    # Write bosch.yml
    print(f"Writing {bosch_yml}...")
    with open(bosch_yml, "w", encoding="utf-8") as f:
        yaml.dump(bosch_cameras, f, default_flow_style=False, sort_keys=False, allow_unicode=True)

    print(f"\nSuccessfully created bosch.yml with {len(bosch_models)} camera models")
    print("\nBosch models extracted:")
    for model in bosch_models:
        print(f"  - {model}")


if __name__ == "__main__":
    main()
