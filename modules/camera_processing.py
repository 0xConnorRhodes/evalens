import csv
import io
import re
import sys
import tomllib
import zipfile
from collections import Counter
from pathlib import Path

import yaml
from pymongo import MongoClient

from modules.config import load_config

_MONGO_CFG = load_config()["mongodb"]
MONGO_URI = _MONGO_CFG["uri"]
MONGO_DB = _MONGO_CFG["database"]
MONGO_COLL = _MONGO_CFG["collection"]

_STRICT_NS = "http://purl.oclc.org/ooxml/spreadsheetml/main"
_TRANS_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_STRICT_REL = "http://purl.oclc.org/ooxml/officeDocument/relationships"
_TRANS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _convert_strict_xlsx(filepath):
    buf = io.BytesIO()
    with zipfile.ZipFile(filepath, "r") as zin:
        with zipfile.ZipFile(buf, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename.endswith(".xml") or item.filename.endswith(".rels"):
                    text = data.decode("utf-8")
                    text = text.replace(_STRICT_NS, _TRANS_NS)
                    text = text.replace(_STRICT_REL, _TRANS_REL)
                    text = text.replace(' conformance="strict"', "")
                    data = text.encode("utf-8")
                zout.writestr(item, data)
    buf.seek(0)
    return buf


def load_spreadsheet(filepath):
    import openpyxl

    path = Path(filepath)
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xls"):
        with zipfile.ZipFile(filepath, "r") as z:
            names = z.namelist()
            wb_xml = z.read("xl/workbook.xml").decode("utf-8") if "xl/workbook.xml" in names else ""
        source = filepath
        if _STRICT_NS in wb_xml:
            source = _convert_strict_xlsx(filepath)
        wb = openpyxl.load_workbook(source)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        return rows
    with open(filepath, newline="") as f:
        reader = csv.reader(f)
        return [tuple(row) for row in reader]


def load_manufacturer_config():
    config_path = Path(__file__).parent.parent / "config" / "manufacturer_names.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def match_manufacturer(text, config):
    text_stripped = text.strip()
    text_lower = text_stripped.lower()
    candidates = []
    for key, info in config.items():
        names = [info["name"]] + info.get("alternate_names", [])
        for name in names:
            name_lower = name.lower()
            if text_lower.startswith(name_lower):
                remaining = text_stripped[len(name) :].strip()
                candidates.append((len(name), key, remaining))
    if candidates:
        candidates.sort(key=lambda x: -x[0])
        return candidates[0][1], candidates[0][2]
    return None, text_stripped


def load_generic_names_config():
    config_path = Path(__file__).parent.parent / "config" / "generic_names.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)["generic_names"]


def load_descriptions_config():
    config_path = Path(__file__).parent.parent / "config" / "descriptions_to_strip.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)["descriptions"]


def detect_description_phrases(texts, descriptions):
    sorted_descs = sorted(descriptions, key=len, reverse=True)
    found = set()
    for text in texts:
        text_stripped = text.strip()
        text_lower = text_stripped.lower()
        for desc in sorted_descs:
            desc_lower = desc.lower()
            if text_lower.endswith(desc_lower):
                boundary_pos = len(text_stripped) - len(desc)
                if boundary_pos == 0 or text_stripped[boundary_pos - 1].isspace():
                    found.add(desc)
                    break
    return found


def strip_description(text, descriptions):
    sorted_descs = sorted(descriptions, key=len, reverse=True)
    text_stripped = text.strip()
    while True:
        text_lower = text_stripped.lower()
        matched = False
        for desc in sorted_descs:
            desc_lower = desc.lower()
            if text_lower.endswith(desc_lower):
                boundary_pos = len(text_stripped) - len(desc)
                if boundary_pos == 0 or text_stripped[boundary_pos - 1].isspace():
                    text_stripped = text_stripped[:boundary_pos].strip()
                    matched = True
                    break
        if not matched:
            return text_stripped


def _check_duplicates(data_rows, col_idx):
    values = []
    for row in data_rows:
        val = str(row[col_idx] or "").strip()
        if val:
            values.append(val)
    counts = Counter(values)
    return {v: c for v, c in counts.items() if c > 1}


def _extract_address(val):
    ip_match = re.search(r"(\d+\.\d+\.\d+\.\d+)", str(val or ""))
    if ip_match:
        return ip_match.group(1)
    return str(val or "").strip()


def _check_address_duplicates(data_rows, col_idx):
    values = []
    for row in data_rows:
        addr = _extract_address(row[col_idx])
        if addr:
            values.append(addr)
    counts = Counter(values)
    return {v: c for v, c in counts.items() if c > 1}


def display_table(headers, data_rows, n=3):
    col_count = len(headers)
    label_w = max(len(str(h or "")) for h in headers) + 5
    sample_rows = data_rows[:n]

    for idx, row in enumerate(sample_rows):
        if idx > 0:
            print()
        print(f"--- Row {idx + 1} ---")
        for i in range(col_count):
            val = str(row[i] or "") if i < len(row) else ""
            header_label = f"{i + 1}: {headers[i] or ''}"
            print(f"  {header_label:<{label_w}}  {val}")

    total = len(data_rows)
    if total > n:
        print(f"\n  ... ({total - n} more rows)")


def extract_cameras(rows, mfr_col, model_col, count=False, filepath=None):
    config = load_manufacturer_config()
    generic_names = load_generic_names_config()
    generic_lower = {gn.lower() for gn in generic_names}
    descriptions = load_descriptions_config()

    generic_found = []
    filtered_rows = []
    for row in rows:
        if model_col is None:
            val = str(row[mfr_col] or "").strip()
            if not val:
                filtered_rows.append(row)
                continue
            _, model_part = match_manufacturer(val, config)
            if model_part.lower() in generic_lower:
                generic_found.append(val)
                continue
        else:
            val = str(row[model_col] or "").strip()
            if val and val.lower() in generic_lower:
                generic_found.append(val)
                continue
        filtered_rows.append(row)

    if generic_found:
        unique_generic = sorted(set(generic_found))
        print(
            f"\nWarning: {len(generic_found)} generic name(s) found "
            "(not specific camera models, skipping):"
        )
        for gn in unique_generic:
            print(f"  - {gn}")

    raw_texts = []
    for row in filtered_rows:
        if model_col is None:
            val = str(row[mfr_col] or "").strip()
        else:
            val = str(row[model_col] or "").strip()
        if val:
            raw_texts.append(val)

    found = detect_description_phrases(raw_texts, descriptions)

    if found:
        print("\nDetected camera description suffixes (will be stripped):")
        for desc in sorted(found):
            print(f"  - {desc}")

    cameras = {}
    unmatched = []

    for idx, row in enumerate(filtered_rows):
        if model_col is None:
            raw = str(row[mfr_col] or "").strip()
            if not raw:
                continue
            manufacturer, model = match_manufacturer(raw, config)
            if manufacturer is None:
                unmatched.append(
                    {
                        "file": filepath,
                        "row": idx + 2,
                        "value": raw,
                        "full_row": row,
                    }
                )
                continue
            model = strip_description(model, descriptions)
        else:
            raw_mfr = str(row[mfr_col] or "").strip()
            raw_model = str(row[model_col] or "").strip()
            if not raw_mfr or not raw_model:
                continue
            manufacturer, _ = match_manufacturer(raw_mfr, config)
            if manufacturer is None:
                unmatched.append(
                    {
                        "file": filepath,
                        "row": idx + 2,
                        "value": raw_mfr,
                        "full_row": row,
                    }
                )
                continue
            model = strip_description(raw_model, descriptions)

        if model:
            key = (manufacturer, model)
            if count:
                cameras[key] = cameras.get(key, 0) + 1
            else:
                cameras[key] = True

    return cameras, unmatched, config


def print_camera_summary(cameras):
    if not cameras:
        return
    unique_mfrs = sorted({mfr for mfr, _ in cameras})
    print(f"\nMatched {len(unique_mfrs)} manufacturer(s):")
    for mfr in unique_mfrs:
        count = sum(1 for m, _ in cameras if m == mfr)
        print(f"  {mfr}: {count} model{'s' if count != 1 else ''}")
    print(f"\nMatched {len(cameras)} unique camera(s):")
    for mfr, model in sorted(cameras):
        print(f"  {mfr} {model}")


def prompt_unmatched(unmatched, cameras):
    if not unmatched:
        return
    unique_values = sorted({u["value"] for u in unmatched})
    print(
        f"\nWarning: could not match manufacturers for {len(unique_values)} value(s):"
    )
    for val in unique_values:
        entries = [u for u in unmatched if u["value"] == val]
        print(f'\n  "{val}"')
        for entry in entries:
            file_label = entry["file"] or "(unknown file)"
            row_label = entry["row"]
            row_data = entry["full_row"]
            row_str = " | ".join(str(c or "") for c in row_data)
            print(f"    {file_label}, row {row_label}: {row_str}")
    if not cameras:
        sys.exit(1)
    answer = (
        input("\nProceed with adding matched cameras only? [y/n]: ").strip().lower()
    )
    if answer not in ("y", "yes"):
        sys.exit(1)


def filter_by_manufacturer(cameras, manufacturer_filter, config):
    if not manufacturer_filter:
        return cameras
    requested = [m.strip().lower() for m in manufacturer_filter.split(",") if m.strip()]
    valid_keys = {k.lower() for k in config}
    unknown = [m for m in requested if m not in valid_keys]
    if unknown:
        print(f"\nError: unknown manufacturer(s): {', '.join(unknown)}")
        print(f"Valid manufacturers: {', '.join(sorted(valid_keys))}")
        sys.exit(1)
    allowed = set(requested)
    filtered_cameras = {
        (mfr, model): v for (mfr, model), v in cameras.items() if mfr.lower() in allowed
    }
    skipped = set(cameras.keys()) - set(filtered_cameras.keys())
    if skipped:
        print(
            f"\nFiltered out {len(skipped)} camera(s) not matching manufacturer '{manufacturer_filter}':"
        )
        for mfr, model in sorted(skipped):
            print(f"  {mfr} {model}")
    return filtered_cameras


def write_cameras_to_db(cameras, specs, coll, dry_run=False):
    spec_label = ", ".join(specs)
    new_cameras = []
    existing_missing_spec = []
    existing_has_spec = []

    for mfr, model in sorted(cameras):
        existing = coll.find_one({"manufacturer": mfr, "model": model})
        if existing is None:
            new_cameras.append((mfr, model))
        elif any(s not in existing or existing.get(s) is None for s in specs):
            existing_missing_spec.append((mfr, model))
        else:
            existing_has_spec.append((mfr, model))

    if existing_has_spec:
        print(f"\n{len(existing_has_spec)} cameras already have '{spec_label}':")
        for mfr, model in existing_has_spec:
            print(f"  {mfr} {model}")

    to_research = []

    if existing_missing_spec:
        print(
            f"\n{len(existing_missing_spec)} cameras exist but lack '{spec_label}' (will be flagged):"
        )
        for mfr, model in existing_missing_spec:
            print(f"  {mfr} {model}")
        if not dry_run:
            for mfr, model in existing_missing_spec:
                coll.update_one(
                    {"manufacturer": mfr, "model": model},
                    {"$set": {"status": "research", "to_research": specs}},
                )
        to_research.extend(existing_missing_spec)

    if new_cameras:
        print(f"\n{len(new_cameras)} cameras not in database (will be added):")
        for mfr, model in new_cameras:
            print(f"  {mfr} {model}")
        if not dry_run:
            for mfr, model in new_cameras:
                coll.insert_one(
                    {
                        "manufacturer": mfr,
                        "model": model,
                        "status": "research",
                        "to_research": specs,
                    }
                )
        to_research.extend(new_cameras)

    if to_research:
        if dry_run:
            print(
                f"\n[DRY RUN] {len(to_research)} cameras would be marked with status='research' (missing: {spec_label})"
            )
        else:
            print(f"\n{len(to_research)} cameras marked with status='research'")


def _load_column_config():
    path = Path.cwd() / "camdb.toml"
    if not path.exists():
        return None
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
        return data.get("column_mapping")
    except Exception:
        return None


def _save_column_config(
    combined, mfr_col, model_col, ip_col=None, mac_col=None, input_mode="per-camera"
):
    path = Path.cwd() / "camdb.toml"
    with open(path, "w") as f:
        f.write("[column_mapping]\n")
        if combined:
            f.write("combined = true\n")
            f.write(f"column = {mfr_col + 1}\n")
        else:
            f.write("combined = false\n")
            f.write(f"manufacturer_column = {mfr_col + 1}\n")
            f.write(f"model_column = {model_col + 1}\n")
        if ip_col is not None:
            f.write(f"ip_column = {ip_col + 1}\n")
        else:
            f.write('ip_column = "none"\n')
        if mac_col is not None:
            f.write(f"mac_column = {mac_col + 1}\n")
        else:
            f.write('mac_column = "none"\n')
        f.write(f'input_mode = "{input_mode}"\n')


def prompt_columns(headers, data_rows):
    saved = _load_column_config()
    if saved:
        if saved.get("combined", False):
            mfr_col = saved["column"] - 1
            model_col = None
            print(f"Using saved column config: combined column {saved['column']}")
        else:
            mfr_col = saved["manufacturer_column"] - 1
            model_col = saved["model_column"] - 1
            print(
                f"Using saved column config: manufacturer={saved['manufacturer_column']}, model={saved['model_column']}"
            )

        ip_col = None
        raw_ip = saved.get("ip_column")
        if raw_ip and raw_ip != "none":
            ip_col = raw_ip - 1
            print(f"Using saved IP address column: {raw_ip}")
        else:
            print("IP address column: skipped")

        mac_col = None
        raw_mac = saved.get("mac_column")
        if raw_mac and raw_mac != "none":
            mac_col = raw_mac - 1
            print(f"Using saved MAC address column: {raw_mac}")
        else:
            print("MAC address column: skipped")

        input_mode = saved.get("input_mode", "per-camera")
        print(f"Input mode: {input_mode}")

        return mfr_col, model_col, ip_col, mac_col, input_mode

    print()
    display_table(headers, data_rows)
    print()

    combined = (
        input("Is there a combined manufacturer and model column? [y/n]: ")
        .strip()
        .lower()
    )
    if combined in ("y", "yes"):
        col_num = input("Select column number for manufacturer/model: ").strip()
        mfr_col = int(col_num) - 1
        model_col = None
    else:
        mfr_col = int(input("Select column number for manufacturer: ").strip()) - 1
        model_col = int(input("Select column number for model: ").strip()) - 1

    ip_col = None
    ip_input = input(
        "Select column number for IP address (leave blank to skip): "
    ).strip()
    if ip_input:
        ip_col = int(ip_input) - 1

    mac_col = None
    mac_input = input(
        "Select column number for MAC address (leave blank to skip): "
    ).strip()
    if mac_input:
        mac_col = int(mac_input) - 1

    input_mode = "per-camera"
    has_dupes = False

    if ip_col is not None:
        ip_dupes = _check_address_duplicates(data_rows, ip_col)
        if ip_dupes:
            has_dupes = True
            print(f"\nDuplicate IP addresses found ({len(ip_dupes)}):")
            for ip, count in sorted(ip_dupes.items(), key=lambda x: -x[1]):
                print(f"  {ip}: {count} occurrences")

    if mac_col is not None:
        mac_dupes = _check_duplicates(data_rows, mac_col)
        if mac_dupes:
            has_dupes = True
            print(f"\nDuplicate MAC addresses found ({len(mac_dupes)}):")
            for mac, count in sorted(mac_dupes.items(), key=lambda x: -x[1]):
                print(f"  {mac}: {count} occurrences")

    if has_dupes:
        answer = (
            input(
                "\nIs this input sheet one line per-stream "
                "(as opposed to one line per-camera)? [y/n]: "
            )
            .strip()
            .lower()
        )
        if answer in ("y", "yes"):
            input_mode = "per-stream"

    _save_column_config(
        combined in ("y", "yes"), mfr_col, model_col, ip_col, mac_col, input_mode
    )

    return mfr_col, model_col, ip_col, mac_col, input_mode


def prompt_separate_columns(headers, data_rows):
    print()
    display_table(headers, data_rows)
    print()

    mfr_col = int(input("Select column number for manufacturer: ").strip()) - 1
    model_col = int(input("Select column number for model: ").strip()) - 1

    return mfr_col, model_col
