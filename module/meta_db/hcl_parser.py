import csv
from pathlib import Path


def normalize_manufacturer(name: str, mappings: dict[str, str]) -> str:
    """Normalize manufacturer name using alternate_manufacturer_names mappings."""
    normalized = name.strip().lower()
    return mappings.get(normalized, normalized)


def normalize_model(model: str) -> str:
    """Normalize model name by removing known manufacturer prefixes."""
    model = model.strip()
    for prefix in ["VIVOTEK ", "AXIS "]:
        if model.startswith(prefix):
            return model[len(prefix):].strip()
    return model


def load_hcl_csv(path: Path, mappings: dict[str, str]) -> dict[str, list[dict]]:
    """
    Load the Verkada HCL CSV and group by normalized manufacturer.
    Returns {normalized_manufacturer: [model_dicts]} where each model dict has
    original_model, normalized_model, firmware, notes.
    """
    hcl_data: dict[str, list[dict]] = {}

    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    # Find CSV header line (handles files with preamble content)
    csv_start = None
    for i, line in enumerate(lines):
        if line.startswith("Manufacturer,"):
            csv_start = i
            break

    if csv_start is None:
        raise ValueError("Could not find CSV header in file")

    reader = csv.DictReader(lines[csv_start:])
    for row in reader:
        manufacturer = row["Manufacturer"].strip()
        model = row["Model Name"].strip()
        firmware = row["Minimum Firmware Supported"].strip()
        notes = row["Notes"].strip()

        if not manufacturer or not model:
            continue

        norm_mfg = normalize_manufacturer(manufacturer, mappings)
        hcl_data.setdefault(norm_mfg, []).append({
            "original_model": model,
            "normalized_model": normalize_model(model),
            "firmware": firmware if firmware else None,
            "notes": notes if notes else None,
        })

    return hcl_data


def find_model_in_hcl(yaml_model: str, hcl_models: list[dict]) -> dict | None:
    """Find a matching model in the HCL model list."""
    yaml_norm = normalize_model(yaml_model)

    for hcl in hcl_models:
        if yaml_model.lower() == hcl["original_model"].lower():
            return hcl
        if yaml_norm.lower() == hcl["normalized_model"].lower():
            return hcl
        if (yaml_norm.lower() in hcl["normalized_model"].lower() or
                hcl["normalized_model"].lower() in yaml_norm.lower()):
            return hcl

    return None
