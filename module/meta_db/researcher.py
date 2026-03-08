import tempfile
import urllib.request
import warnings
import sys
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

# Suppress "Loop ... is closed" ResourceWarning from subprocess transports GC'd after loop close
warnings.filterwarnings("ignore", message="Loop.*is closed", category=ResourceWarning)

# Suppress "Exception ignored in: BaseSubprocessTransport.__del__" RuntimeError
_orig_unraisablehook = sys.unraisablehook
def _filter_loop_closed(unraisable):
    if isinstance(unraisable.exc_value, RuntimeError) and "Event loop is closed" in str(unraisable.exc_value):
        return
    _orig_unraisablehook(unraisable)
sys.unraisablehook = _filter_loop_closed

# Suppress "Loop ... is closed" asyncio logger warnings (goes through logging, not warnings module)
import logging
class _SuppressLoopClosed(logging.Filter):
    def filter(self, record):
        return "is closed" not in record.getMessage()
logging.getLogger("asyncio").addFilter(_SuppressLoopClosed())

from meta_db.datasheet_finder import find_datasheet_url
from meta_db.pdf_extractor import extract_resolution_from_pdf
from meta_db.yaml_db import load_entries, save_entries
from meta_db.manufacturer_map import load_mappings, map_to_yaml_name


def _is_pdf(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"%PDF"
    except OSError:
        return False

MANUFACTURER_DOMAINS = {
    "vivotek": ["vivotek.com"],
    "axis": ["axis.com"],
    "hanwha": ["hanwhavision.com"],
    "panasonic": ["i-pro.com"],
    "avigilon": ["avigilon.com"],
    "arecont": ["arecontvision.com"],
    "sony": ["sony.com", "pro.sony"],
    "2n": ["2n.com"],
    "advidia": ["i-pro.com", "a1securitycameras.com"],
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
                req = urllib.request.Request(entry["datasheet"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(f"  [{manufacturer_key}/{model}] Failed to download datasheet: {e}")
                return
            if not _is_pdf(tmp_path):
                print(f"  [{manufacturer_key}/{model}] Downloaded file is not a PDF, skipping.")
                return
        else:
            print(f"  [{manufacturer_key}/{model}] Searching for datasheet URL...")
            camera_model = f"{manufacturer_key} {model}"
            url = find_datasheet_url(camera_model, manufacturer_key, domains)
            if not url:
                print(f"  [{manufacturer_key}/{model}] No datasheet URL found, skipping.")
                return
            print(f"  [{manufacturer_key}/{model}] Found URL: {url}")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(f"  [{manufacturer_key}/{model}] Failed to download PDF: {e}")
                return
            if not _is_pdf(tmp_path):
                print(f"  [{manufacturer_key}/{model}] Downloaded file is not a PDF, skipping.")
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
