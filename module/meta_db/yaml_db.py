from pathlib import Path

import yaml


def load_model_set(yaml_file: Path) -> set[str]:
    """Load all model names (including also_matches aliases) into a set."""
    if not yaml_file.exists():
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


def load_entries(yaml_file: Path) -> list[dict]:
    """Load all entries from a YAML file."""
    if not yaml_file.exists():
        return []

    with open(yaml_file, "r") as f:
        return yaml.safe_load(f) or []


def save_entries(yaml_file: Path, entries: list[dict]) -> None:
    """Save entries to a YAML file with established formatting."""
    with open(yaml_file, "w") as f:
        for i, camera in enumerate(entries):
            yaml_output = yaml.dump(
                [camera],
                sort_keys=False,
                allow_unicode=True,
                width=float("inf"),
                Dumper=yaml.SafeDumper,
            )
            f.write(yaml_output)
            if i < len(entries) - 1:
                f.write("\n")


def load_as_lookup(yaml_file: Path) -> dict[str, dict]:
    """Load YAML and create a lookup dict by model name, including also_matches aliases."""
    if not yaml_file.exists():
        return {}

    with open(yaml_file, "r") as f:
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
