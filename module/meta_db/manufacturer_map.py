from pathlib import Path

import yaml


def load_mappings(data_dir: Path) -> dict[str, str]:
    """
    Load manufacturer name mappings from alternate_manufacturer_names.yml.
    Returns {lowercase_name -> yaml_stem} covering primary names and all alternates.
    """
    alt_names_file = data_dir / "meta" / "alternate_manufacturer_names.yml"

    if not alt_names_file.exists():
        print(f"Warning: Alternate names file {alt_names_file} not found.")
        return {}

    with open(alt_names_file, "r") as f:
        data = yaml.safe_load(f) or {}

    mappings: dict[str, str] = {}
    for mfg_data in data.values():
        if not mfg_data.get("name"):
            continue
        yaml_stem = mfg_data["name"]
        mappings[yaml_stem.lower()] = yaml_stem
        for alt in mfg_data.get("alternate_names", []):
            mappings[alt.lower()] = yaml_stem

    return mappings


def map_to_yaml_name(manufacturer: str, mappings: dict[str, str]) -> str | None:
    """Map a manufacturer name to its yaml stem using the mappings dict."""
    return mappings.get(manufacturer.lower())
