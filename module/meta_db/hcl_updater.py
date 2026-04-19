from .hcl_parser import find_model_in_hcl
from .mongo_db import load_entries, save_entries, get_all_manufacturers


def build_hcl_entry(hcl_match: dict | None) -> dict:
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


def update_all_from_hcl(hcl_data: dict) -> tuple[int, int]:
    """
    Update all manufacturer entries in MongoDB with HCL data.
    Skips verkada entries.
    Returns (matched_count, total_count).
    """
    total_matched = 0
    total_cameras = 0

    for manufacturer in get_all_manufacturers():
        if manufacturer == "verkada":
            continue

        cameras = load_entries(manufacturer)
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

        save_entries(manufacturer, cameras)
        total_matched += matched
        total_cameras += len(cameras)
        print(f"  {manufacturer}: {matched}/{len(cameras)} cameras matched")

    return total_matched, total_cameras
