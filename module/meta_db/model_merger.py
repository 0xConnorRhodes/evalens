from pathlib import Path

import yaml

from .manufacturer_map import load_mappings, map_to_yaml_name
from .mongo_db import load_model_set, load_entries, save_entries


def find_unknown_manufacturers(
    rows: list[dict], manufacturer_col: str, data_dir: Path
) -> list[tuple[str, str]]:
    """
    Find manufacturers in rows that have no YAML mapping.
    Returns list of (csv_name, suggested_stem) tuples, deduplicated by lowercase name.
    """
    mappings = load_mappings(data_dir)

    seen: set[str] = set()
    unknown: list[tuple[str, str]] = []
    for row in rows:
        name = row.get(manufacturer_col, "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        if map_to_yaml_name(name, mappings) is None:
            suggested_stem = name.lower().replace(" ", "_")
            unknown.append((name, suggested_stem))

    return unknown


def create_manufacturer_file(csv_name: str, stem: str, data_dir: Path) -> None:
    """
    Register a new manufacturer in alternate_manufacturer_names.yml.
    With MongoDB, no file creation is needed.
    """
    alt_names_file = data_dir / "meta" / "alternate_manufacturer_names.yml"
    with open(alt_names_file, "r") as f:
        data = yaml.safe_load(f) or {}

    if stem not in data:
        data[stem] = {"name": stem, "alternate_names": [csv_name]}
    elif csv_name not in data[stem].get("alternate_names", []):
        data[stem].setdefault("alternate_names", []).append(csv_name)
    else:
        return

    with open(alt_names_file, "w") as f:
        yaml.dump(data, f, sort_keys=False, allow_unicode=True)


def add_alternate_name(csv_name: str, existing_stem: str, data_dir: Path) -> None:
    """
    Add csv_name as an alternate name for existing_stem in
    alternate_manufacturer_names.yml. Idempotent.
    """
    alt_names_file = data_dir / "meta" / "alternate_manufacturer_names.yml"
    with open(alt_names_file, "r") as f:
        data = yaml.safe_load(f) or {}

    if existing_stem not in data:
        return

    alt_names = data[existing_stem].setdefault("alternate_names", [])
    if csv_name in alt_names:
        return

    alt_names.append(csv_name)
    with open(alt_names_file, "w") as f:
        yaml.dump(data, f, sort_keys=False, allow_unicode=True)


def find_missing_models(
    rows: list[dict], manufacturer_col: str, model_col: str, data_dir: Path
) -> dict[str, tuple[str, list[str]]]:
    """
    Find models in rows that are not in the database.
    Returns {manufacturer: (manufacturer_key, [missing_models])}.
    """
    mappings = load_mappings(data_dir)

    manufacturer_models: dict[str, set[str]] = {}
    for row in rows:
        manufacturer = row.get(manufacturer_col, "").strip()
        model = row.get(model_col, "").strip()
        if manufacturer and model:
            manufacturer_models.setdefault(manufacturer, set()).add(model)

    missing: dict[str, tuple[str, list[str]]] = {}
    for manufacturer, csv_models in sorted(manufacturer_models.items()):
        manufacturer_key = map_to_yaml_name(manufacturer, mappings)
        if not manufacturer_key:
            print(f"Warning: Unknown manufacturer '{manufacturer}', skipping...")
            continue

        db_models = load_model_set(manufacturer_key)
        absent = sorted(csv_models - db_models)
        if absent:
            missing[manufacturer] = (manufacturer_key, absent)

    return missing


def add_missing_models(
    missing: dict[str, tuple[str, list[str]]], data_dir: Path = None
) -> dict[str, list[str]]:
    """
    Add missing models to MongoDB with minimal entries.
    Returns {manufacturer: [added_models]}.
    """
    added: dict[str, list[str]] = {}

    for manufacturer, (manufacturer_key, models) in missing.items():
        existing = load_entries(manufacturer_key)
        proper_name = (
            existing[0].get("manufacturer", manufacturer_key)
            if existing
            else manufacturer_key
        )

        for model in models:
            existing.append({"manufacturer": proper_name, "model": model})

        save_entries(manufacturer_key, existing)
        added[manufacturer] = models
        print(f"  Added {len(models)} models for {manufacturer}")

    return added
