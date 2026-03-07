from pathlib import Path

from .hcl_parser import find_model_in_hcl
from .yaml_db import load_entries, save_entries


def build_hcl_entry(hcl_match: dict | None) -> dict:
    """Build a verkada_hcl dict from an HCL match (or None for no match)."""
    if not hcl_match:
        return {"listed": False}

    entry: dict = {"listed": True}

    if hcl_match["notes"] and "RTSP support only" in hcl_match["notes"]:
        entry["rtsp_only"] = True

    if hcl_match["notes"]:
        entry["notes"] = hcl_match["notes"].rstrip()

    if hcl_match["firmware"]:
        entry["minimum_firmware_version"] = hcl_match["firmware"]

    return entry


def update_all_from_hcl(hcl_data: dict, data_dir: Path) -> tuple[int, int]:
    """
    Update all manufacturer YAML files in data_dir with HCL data.
    Skips verkada.yml and files in meta/ subdirectory.
    Returns (matched_count, total_count).
    """
    total_matched = 0
    total_cameras = 0

    for yaml_file in sorted(data_dir.glob("*.yml")):
        if yaml_file.name == "verkada.yml":
            continue

        manufacturer = yaml_file.stem
        cameras = load_entries(yaml_file)
        manufacturer_hcl = hcl_data.get(manufacturer, [])

        matched = 0
        for camera in cameras:
            model = camera.get("model", "")
            if not model:
                continue
            hcl_match = find_model_in_hcl(model, manufacturer_hcl)
            camera["verkada_hcl"] = build_hcl_entry(hcl_match)
            if hcl_match:
                matched += 1
                print(f"  Matched: {model} -> {hcl_match['original_model']}")
            else:
                print(f"  Not found: {model}")

        save_entries(yaml_file, cameras)
        total_matched += matched
        total_cameras += len(cameras)
        print(f"  {manufacturer}: {matched}/{len(cameras)} cameras matched")

    return total_matched, total_cameras
