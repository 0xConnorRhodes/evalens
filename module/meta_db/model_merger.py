from pathlib import Path

import yaml

from .manufacturer_map import load_mappings, map_to_yaml_name
from .yaml_db import load_model_set, load_entries, save_entries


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
    Create an empty YAML file at data/<stem>.yml and register the manufacturer
    in alternate_manufacturer_names.yml. Idempotent.
    """
    yaml_file = data_dir / f"{stem}.yml"
    if not yaml_file.exists():
        yaml_file.write_text("")

    alt_names_file = data_dir / "meta" / "alternate_manufacturer_names.yml"
    with open(alt_names_file, "r") as f:
        data = yaml.safe_load(f) or {}

    if stem not in data:
        data[stem] = {"name": stem, "alternate_names": [csv_name]}
    elif csv_name not in data[stem].get("alternate_names", []):
        data[stem].setdefault("alternate_names", []).append(csv_name)
    else:
        return  # already registered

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
        return  # already present

    alt_names.append(csv_name)
    with open(alt_names_file, "w") as f:
        yaml.dump(data, f, sort_keys=False, allow_unicode=True)


def find_missing_models(
    rows: list[dict], manufacturer_col: str, model_col: str, data_dir: Path
) -> dict[str, tuple[Path, list[str]]]:
    """
    Find models in rows that are not in the YAML database.
    Returns {manufacturer: (yaml_file, [missing_models])}.
    """
    mappings = load_mappings(data_dir)

    manufacturer_models: dict[str, set[str]] = {}
    for row in rows:
        manufacturer = row.get(manufacturer_col, "").strip()
        model = row.get(model_col, "").strip()
        if manufacturer and model:
            manufacturer_models.setdefault(manufacturer, set()).add(model)

    missing: dict[str, tuple[Path, list[str]]] = {}
    for manufacturer, csv_models in sorted(manufacturer_models.items()):
        yaml_name = map_to_yaml_name(manufacturer, mappings)
        if not yaml_name:
            print(f"Warning: Unknown manufacturer '{manufacturer}', skipping...")
            continue

        yaml_file = data_dir / f"{yaml_name}.yml"
        yaml_models = load_model_set(yaml_file)
        absent = sorted(csv_models - yaml_models)
        if absent:
            missing[manufacturer] = (yaml_file, absent)

    return missing


def add_missing_models(
    missing: dict[str, tuple[Path, list[str]]], data_dir: Path
) -> dict[str, list[str]]:
    """
    Add missing models to their respective YAML files with minimal entries.
    Returns {manufacturer: [added_models]}.
    """
    added: dict[str, list[str]] = {}

    for manufacturer, (yaml_file, models) in missing.items():
        existing = load_entries(yaml_file)
        proper_name = existing[0].get("manufacturer", yaml_file.stem) if existing else yaml_file.stem

        for model in models:
            existing.append({"manufacturer": proper_name, "model": model})

        save_entries(yaml_file, existing)
        added[manufacturer] = models
        print(f"  Added {len(models)} models to {yaml_file.name} for {manufacturer}")

    return added
