import tempfile
import urllib.request
from pathlib import Path

# Patch: skip unknown message types instead of crashing (SDK bug with rate_limit_event)
import claude_agent_sdk._internal.client as _client
_original_parse = _client.parse_message

def _patched_parse(data):
    try:
        return _original_parse(data)
    except Exception:
        return None

_client.parse_message = _patched_parse

from meta_db.datasheet_finder import find_datasheet_url
from meta_db.pdf_extractor import extract_resolution_from_pdf
from meta_db.yaml_db import load_entries, save_entries
from meta_db.manufacturer_map import load_mappings, map_to_yaml_name

MANUFACTURER_DOMAINS = {
    "vivotek": ["vivotek.com"],
    "axis": ["axis.com"],
    "hanwha": ["hanwhavision.com"],
    "panasonic": ["i-pro.com", "panasonic.com"],
    "advidia": ["i-pro.com"],
}


def _research_one(manufacturer_key: str, model: str, data_dir: Path) -> None:
    yaml_file = data_dir / f"{manufacturer_key}.yml"
    entries = load_entries(yaml_file)

    entry = next((e for e in entries if e.get("model") == model), None)
    if entry is None:
        print(f"  [{manufacturer_key}/{model}] Not found in YAML, skipping.")
        return

    if entry.get("resolution"):
        print(f"  [{manufacturer_key}/{model}] Resolution already set ({entry['resolution']}), skipping.")
        return

    domains = MANUFACTURER_DOMAINS[manufacturer_key]

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        if entry.get("datasheet"):
            print(f"  [{manufacturer_key}/{model}] Datasheet URL already known, downloading...")
            try:
                urllib.request.urlretrieve(entry["datasheet"], tmp_path)
            except Exception as e:
                print(f"  [{manufacturer_key}/{model}] Failed to download datasheet: {e}")
                return
        else:
            print(f"  [{manufacturer_key}/{model}] Searching for datasheet URL...")
            camera_model = f"{manufacturer_key} {model}"
            url = None
            for domain in domains:
                url = find_datasheet_url(camera_model, manufacturer_key, domain)
                if url:
                    break
            if not url:
                print(f"  [{manufacturer_key}/{model}] No datasheet URL found, skipping.")
                return
            print(f"  [{manufacturer_key}/{model}] Found URL: {url}")
            try:
                urllib.request.urlretrieve(url, tmp_path)
            except Exception as e:
                print(f"  [{manufacturer_key}/{model}] Failed to download PDF: {e}")
                return
            entry["datasheet"] = url
            save_entries(yaml_file, entries)
            print(f"  [{manufacturer_key}/{model}] Saved datasheet URL.")

        print(f"  [{manufacturer_key}/{model}] Extracting resolution from PDF...")
        resolution = extract_resolution_from_pdf(tmp_path)
        if resolution:
            entry["resolution"] = resolution
            save_entries(yaml_file, entries)
            print(f"  [{manufacturer_key}/{model}] Saved resolution: {resolution}")
        else:
            print(f"  [{manufacturer_key}/{model}] No megapixel information found in PDF.")
    finally:
        import os
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def run_research(model_counts: dict, data_dir: Path) -> None:
    """Sync entry point: research resolution for cameras missing it."""
    mappings = load_mappings(data_dir)
    cameras: list[tuple[str, str]] = []

    for (model, manufacturer) in model_counts.keys():
        yaml_name = map_to_yaml_name(manufacturer, mappings)
        if yaml_name is None:
            print(f"  Skipping unknown manufacturer: {manufacturer}")
            continue
        manufacturer_key = yaml_name.lower()
        if manufacturer_key not in MANUFACTURER_DOMAINS:
            print(f"  Skipping {manufacturer} (no domain configured)")
            continue
        cameras.append((manufacturer_key, model))

    if not cameras:
        print("No cameras to research.")
        return

    print(f"Researching {len(cameras)} camera(s)...")
    for manufacturer_key, model in cameras:
        _research_one(manufacturer_key, model, data_dir)
