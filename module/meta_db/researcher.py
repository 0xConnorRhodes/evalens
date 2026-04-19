import tempfile
import threading
import os
import subprocess
import warnings
import sys
from urllib.parse import quote_plus
from pathlib import Path

import claude_agent_sdk._internal.client as _client

_original_parse = _client.parse_message


def _patched_parse(data):
    try:
        return _original_parse(data)
    except Exception:
        return None


_client.parse_message = _patched_parse

warnings.filterwarnings("ignore", message="Loop.*is closed", category=ResourceWarning)

_orig_unraisablehook = sys.unraisablehook


def _filter_loop_closed(unraisable):
    if isinstance(unraisable.exc_value, RuntimeError) and "Event loop is closed" in str(
        unraisable.exc_value
    ):
        return
    _orig_unraisablehook(unraisable)


sys.unraisablehook = _filter_loop_closed

import logging


class _SuppressLoopClosed(logging.Filter):
    def filter(self, record):
        return "is closed" not in record.getMessage()


logging.getLogger("asyncio").addFilter(_SuppressLoopClosed())

from meta_db.datasheet_finder import find_datasheet_url
from meta_db.http_util import open_url
from meta_db.pdf_extractor import (
    extract_resolution_from_pdf,
    extract_onvif_from_pdf,
    extract_onvif_from_webpage,
)
from meta_db.mongo_db import load_entries, save_entries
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
    entries = load_entries(manufacturer_key)

    entry = next((e for e in entries if e.get("model") == model), None)
    if entry is None:
        print(f"  [{manufacturer_key}/{model}] Not found in DB, skipping.")
        return

    if entry.get("resolution"):
        print(
            f"  [{manufacturer_key}/{model}] Resolution already set ({entry['resolution']}), skipping."
        )
        return

    domains = MANUFACTURER_DOMAINS[manufacturer_key]

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        if entry.get("datasheet"):
            print(
                f"  [{manufacturer_key}/{model}] Datasheet URL already known, downloading..."
            )
            try:
                with open_url(entry["datasheet"]) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(
                    f"  [{manufacturer_key}/{model}] Failed to download datasheet: {e}"
                )
                return
            if not _is_pdf(tmp_path):
                print(
                    f"  [{manufacturer_key}/{model}] Downloaded file is not a PDF, skipping."
                )
                return
        else:
            print(f"  [{manufacturer_key}/{model}] Searching for datasheet URL...")
            camera_model = f"{manufacturer_key} {model}"
            url = find_datasheet_url(camera_model, manufacturer_key, domains)
            if not url:
                print(
                    f"  [{manufacturer_key}/{model}] No datasheet URL found, skipping."
                )
                return
            print(f"  [{manufacturer_key}/{model}] Found URL: {url}")
            try:
                with open_url(url) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(f"  [{manufacturer_key}/{model}] Failed to download PDF: {e}")
                return
            if not _is_pdf(tmp_path):
                print(
                    f"  [{manufacturer_key}/{model}] Downloaded file is not a PDF, skipping."
                )
                return
            entry["datasheet"] = url
            save_entries(manufacturer_key, entries)
            print(f"  [{manufacturer_key}/{model}] Saved datasheet URL.")

        print(f"  [{manufacturer_key}/{model}] Extracting resolution from PDF...")
        resolution = extract_resolution_from_pdf(tmp_path)
        if resolution:
            entry["resolution"] = resolution
            save_entries(manufacturer_key, entries)
            print(f"  [{manufacturer_key}/{model}] Saved resolution: {resolution}")
        else:
            print(
                f"  [{manufacturer_key}/{model}] No megapixel information found in PDF."
            )
    finally:
        import os

        try:
            os.unlink(tmp_path)
        except OSError:
            pass


_ONVIF_RESPONSE_MAP = {
    "profile s": ["S"],
    "onvif listed": "unspecified",
    "profile s not listed": "unspecified",
    "not supported": "none",
}


def _map_onvif_response(response: str):
    return _ONVIF_RESPONSE_MAP.get(response.lower().strip())


_TOPIC_CONFIG = {
    "onvif": {
        "field": "onvif_profile",
        "extract": lambda path: extract_onvif_from_pdf(path),
        "postprocess": _map_onvif_response,
    },
    "resolution": {
        "field": "resolution",
        "extract": lambda path: extract_resolution_from_pdf(path),
        "postprocess": lambda r: r,
    },
}


def _filter_for_user_research(
    model_counts: dict, data_dir: Path, mappings: dict, field: str
) -> list:
    candidates = []
    for model, manufacturer in model_counts.keys():
        manufacturer_key = map_to_yaml_name(manufacturer, mappings)
        if manufacturer_key is None:
            continue
        manufacturer_key = manufacturer_key.lower()
        entries = load_entries(manufacturer_key)
        entry = next((e for e in entries if e.get("model") == model), None)
        if entry is None:
            continue
        hcl = entry.get("verkada_hcl") or {}
        if hcl.get("listed") is True:
            continue
        if entry.get(field) is not None:
            continue
        candidates.append((manufacturer_key, model, entry))
    return candidates


def _extract_in_background(
    url: str,
    manufacturer_key: str,
    model: str,
    data_dir: Path,
    field: str,
    config: dict,
) -> None:
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        try:
            with open_url(url) as resp:
                with open(tmp_path, "wb") as f:
                    f.write(resp.read())
        except Exception as e:
            print(f"\n  [{manufacturer_key}/{model}] Failed to download: {e}")
            return

        if _is_pdf(tmp_path):
            result = config["extract"](tmp_path)
        else:
            print(
                f"\n  [{manufacturer_key}/{model}] Downloaded file is not a PDF, skipping extraction."
            )
            return

        if result is None:
            print(f"\n  [{manufacturer_key}/{model}] No information found in PDF.")
            return

        value = config["postprocess"](result)
        if value is None:
            print(
                f"\n  [{manufacturer_key}/{model}] Unexpected agent response: {result!r}"
            )
            return

        entries = load_entries(manufacturer_key)
        for e in entries:
            if e.get("model") == model:
                e[field] = value
                save_entries(manufacturer_key, entries)
                print(f"\n  [{manufacturer_key}/{model}] Saved {field}: {value}")
                break
    except Exception as e:
        print(f"\n  [{manufacturer_key}/{model}] Error during extraction: {e}")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def run_research_user(
    model_counts: dict, data_dir: Path, topic: str, browser_search: bool = False
) -> None:
    config = _TOPIC_CONFIG[topic]
    field = config["field"]
    mappings = load_mappings(data_dir)
    candidates = _filter_for_user_research(model_counts, data_dir, mappings, field)

    if not candidates:
        print(f"No cameras need {topic} research.")
        return

    print(f"\n{len(candidates)} camera(s) need {topic} research.")
    pending_thread = None

    for i, (manufacturer_key, model, entry) in enumerate(candidates, 1):
        if pending_thread is not None:
            pending_thread.join()
            pending_thread = None

        print(
            f"[{i}/{len(candidates)}] {entry.get('manufacturer', manufacturer_key)} — {model}"
        )
        if entry.get("datasheet"):
            print(f"  Datasheet URL already known: {entry['datasheet']}")
            pending_thread = threading.Thread(
                target=_extract_in_background,
                args=(
                    entry["datasheet"],
                    manufacturer_key,
                    model,
                    data_dir,
                    field,
                    config,
                ),
                daemon=True,
            )
            pending_thread.start()
            continue
        if browser_search:
            from camdb.config import DATASHEET_SEARCH_URL

            query = quote_plus(
                f"{entry.get('manufacturer', manufacturer_key)} {model} datasheet"
            )
            search_url = DATASHEET_SEARCH_URL.format(query=query)
            subprocess.run(["open", "-a", "Google Chrome", search_url], check=False)
        try:
            url = input("  Datasheet URL (blank=skip, q=quit): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        if url.lower() == "q":
            break
        if not url or not url.startswith(("http://", "https://")):
            if url:
                print("  Invalid URL, skipping.")
            continue

        entries = load_entries(manufacturer_key)
        for e in entries:
            if e.get("model") == model:
                e["datasheet"] = url
                save_entries(manufacturer_key, entries)
                print("  Saved datasheet URL.")
                break

        pending_thread = threading.Thread(
            target=_extract_in_background,
            args=(url, manufacturer_key, model, data_dir, field, config),
            daemon=True,
        )
        pending_thread.start()

    if pending_thread is not None:
        print("Waiting for final AI extraction...")
        pending_thread.join()


def _research_one_onvif(manufacturer_key: str, model: str, data_dir: Path) -> None:
    entries = load_entries(manufacturer_key)

    entry = next((e for e in entries if e.get("model") == model), None)
    if entry is None:
        print(f"  [{manufacturer_key}/{model}] Not found in DB, skipping.")
        return

    hcl = entry.get("verkada_hcl") or {}
    if hcl.get("listed") is True:
        print(f"  [{manufacturer_key}/{model}] On HCL, skipping.")
        return

    if entry.get("onvif_profile") is not None:
        print(
            f"  [{manufacturer_key}/{model}] ONVIF profile already set ({entry['onvif_profile']}), skipping."
        )
        return

    domains = MANUFACTURER_DOMAINS[manufacturer_key]

    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as tmp:
        tmp_path = tmp.name

    try:
        if entry.get("datasheet"):
            print(
                f"  [{manufacturer_key}/{model}] Datasheet URL already known, downloading..."
            )
            try:
                with open_url(entry["datasheet"]) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(
                    f"  [{manufacturer_key}/{model}] Failed to download datasheet: {e}"
                )
                return
            if _is_pdf(tmp_path):
                print(
                    f"  [{manufacturer_key}/{model}] Extracting ONVIF info from PDF..."
                )
                result = extract_onvif_from_pdf(tmp_path)
            else:
                print(
                    f"  [{manufacturer_key}/{model}] Extracting ONVIF info from webpage..."
                )
                with open(tmp_path, "rb") as f:
                    content = f.read().decode("utf-8", errors="replace")
                from meta_db.pdf_extractor import _run, _query_onvif_agent

                result = _run(_query_onvif_agent(content))
        else:
            print(f"  [{manufacturer_key}/{model}] Searching for datasheet URL...")
            camera_model = f"{manufacturer_key} {model}"
            url = find_datasheet_url(camera_model, manufacturer_key, domains)
            if not url:
                print(
                    f"  [{manufacturer_key}/{model}] No datasheet URL found, skipping."
                )
                return
            print(f"  [{manufacturer_key}/{model}] Found URL: {url}")
            try:
                with open_url(url) as resp:
                    with open(tmp_path, "wb") as f:
                        f.write(resp.read())
            except Exception as e:
                print(
                    f"  [{manufacturer_key}/{model}] Failed to download datasheet: {e}"
                )
                return
            entry["datasheet"] = url
            save_entries(manufacturer_key, entries)
            print(f"  [{manufacturer_key}/{model}] Saved datasheet URL.")

            if _is_pdf(tmp_path):
                print(
                    f"  [{manufacturer_key}/{model}] Extracting ONVIF info from PDF..."
                )
                result = extract_onvif_from_pdf(tmp_path)
            else:
                print(
                    f"  [{manufacturer_key}/{model}] Extracting ONVIF info from webpage..."
                )
                with open(tmp_path, "rb") as f:
                    content = f.read().decode("utf-8", errors="replace")
                from meta_db.pdf_extractor import _run, _query_onvif_agent

                result = _run(_query_onvif_agent(content))

        if result is None:
            print(f"  [{manufacturer_key}/{model}] No ONVIF information found.")
            return

        onvif_value = _map_onvif_response(result)
        if onvif_value is None:
            print(
                f"  [{manufacturer_key}/{model}] Unexpected agent response: {result!r}"
            )
            return

        entry["onvif_profile"] = onvif_value
        save_entries(manufacturer_key, entries)
        print(f"  [{manufacturer_key}/{model}] Saved onvif_profile: {onvif_value}")
    finally:
        import os

        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def run_research_onvif(model_counts: dict, data_dir: Path) -> None:
    mappings = load_mappings(data_dir)
    cameras: list[tuple[str, str]] = []

    for model, manufacturer in model_counts.keys():
        manufacturer_key = map_to_yaml_name(manufacturer, mappings)
        if manufacturer_key is None:
            print(f"  Skipping unknown manufacturer: {manufacturer}")
            continue
        manufacturer_key = manufacturer_key.lower()
        if manufacturer_key not in MANUFACTURER_DOMAINS:
            print(f"  Skipping {manufacturer} (no domain configured)")
            continue
        cameras.append((manufacturer_key, model))

    if not cameras:
        print("No cameras to research.")
        return

    print(f"Researching {len(cameras)} camera(s)...")
    for manufacturer_key, model in cameras:
        _research_one_onvif(manufacturer_key, model, data_dir)


def run_research(model_counts: dict, data_dir: Path) -> None:
    mappings = load_mappings(data_dir)
    cameras: list[tuple[str, str]] = []

    for model, manufacturer in model_counts.keys():
        manufacturer_key = map_to_yaml_name(manufacturer, mappings)
        if manufacturer_key is None:
            print(f"  Skipping unknown manufacturer: {manufacturer}")
            continue
        manufacturer_key = manufacturer_key.lower()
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
