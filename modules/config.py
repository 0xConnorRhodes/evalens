import tomllib
from pathlib import Path

_CONFIG_PATH = Path(__file__).parent.parent / "config.toml"


def load_config() -> dict:
    with open(_CONFIG_PATH, "rb") as f:
        return tomllib.load(f)


def set_config_value(section, key, value):
    with open(_CONFIG_PATH, "r") as f:
        lines = f.readlines()

    toml_val = f'"{value}"' if isinstance(value, str) else str(value)
    target_line = f"{key} = {toml_val}\n"

    in_section = False
    insert_idx = None
    found = False

    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped == f"[{section}]":
            in_section = True
            insert_idx = i + 1
            continue
        if in_section:
            if stripped.startswith("[") and not stripped.startswith(f"[{section}."):
                in_section = False
                continue
            if stripped.split("=")[0].strip() == key:
                lines[i] = target_line
                found = True
                break

    if not found and insert_idx is not None:
        lines.insert(insert_idx, target_line)

    with open(_CONFIG_PATH, "w") as f:
        f.writelines(lines)
