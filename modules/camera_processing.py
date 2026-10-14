import csv
import io
import re
import sys
import tomllib
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import yaml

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


def dedup_per_stream_rows(data_rows, name_col, mfr_col, model_col):
    if name_col is None or len(data_rows) < 4:
        return data_rows

    config = _load_full_config()
    dedup_config = config.get("dedup", {})

    # Combined mode has no separate model column; the combined text is the model.
    if model_col is None:
        model_col = mfr_col

    groups = defaultdict(list)
    for row in data_rows:
        mfr = str(row[mfr_col] or "").strip()
        model = str(row[model_col] or "").strip()
        groups[(mfr, model)].append(row)

    filtered = []
    parent_count = 0
    dup_count = 0
    config_changed = False

    for (mfr, model), rows in groups.items():
        if len(rows) < 4:
            seen = set()
            for row in rows:
                rk = tuple(str(c or "") for c in row)
                if rk not in seen:
                    seen.add(rk)
                    filtered.append(row)
            continue

        names = [str(row[name_col] or "").strip() for row in rows]
        unique_names = set(names)

        potential_parents = {}
        for name in unique_names:
            if not name:
                continue
            children = sorted(
                other
                for other in unique_names
                if other != name
                and re.match(re.escape(name) + r"\s*\(\d+\)", other)
            )
            if children:
                potential_parents[name] = children

        name_counts = Counter(names)
        potential_dups = {n: c for n, c in name_counts.items() if c > 1}

        model_dedup = dedup_config.get(model, {})
        remove_set = set(model_dedup.get("remove", []))
        keep_set = set(model_dedup.get("keep", []))

        parents_to_remove = set()
        unresolved_parents = {}
        if potential_parents:
            print(f"\nDetected potential parent/head rows for \"{model}\":")
        for name, children in sorted(potential_parents.items()):
            if name in remove_set:
                parents_to_remove.add(name)
                print(f"  [saved] \"{name}\" -> remove")
            elif name in keep_set:
                print(f"  [saved] \"{name}\" -> keep")
            else:
                print(f"  {name}")
                for child in children:
                    print(f"    {child}")
                unresolved_parents[name] = children
        if unresolved_parents:
            answer = input(
                f"\n  Remove all {len(unresolved_parents)} parent/head rows? [y/n]: "
            ).strip().lower()
            if answer in ("y", "yes"):
                parents_to_remove.update(unresolved_parents)
                remove_set.update(unresolved_parents)
            else:
                keep_set.update(unresolved_parents)
            config_changed = True

        dups_to_remove = set()
        dup_candidates = {
            n: c for n, c in potential_dups.items() if n not in parents_to_remove
        }
        unresolved_dups = {}
        if dup_candidates:
            print(f"\nDetected potential duplicate rows for \"{model}\":")
        for name, count in sorted(dup_candidates.items()):
            if name in remove_set:
                dups_to_remove.add(name)
                print(f"  [saved] \"{name}\" (x{count}) -> remove")
            elif name in keep_set:
                print(f"  [saved] \"{name}\" (x{count}) -> keep")
            else:
                print(f"  \"{name}\" appears {count} times")
                unresolved_dups[name] = count
        if unresolved_dups:
            answer = input(
                f"\n  Remove all {len(unresolved_dups)} duplicate sets? [y/n]: "
            ).strip().lower()
            if answer in ("y", "yes"):
                dups_to_remove.update(unresolved_dups)
                remove_set.update(unresolved_dups)
            else:
                keep_set.update(unresolved_dups)
            config_changed = True

        new_model_dedup = {
            "remove": sorted(remove_set),
            "keep": sorted(keep_set),
        }
        if new_model_dedup != dedup_config.get(model, {}):
            config_changed = True
            dedup_config[model] = new_model_dedup

        seen = set()
        for row in rows:
            name = str(row[name_col] or "").strip()
            if name in parents_to_remove:
                parent_count += 1
                continue
            rk = tuple(str(c or "") for c in row)
            if rk in seen:
                if name in dups_to_remove:
                    dup_count += 1
                    continue
            seen.add(rk)
            filtered.append(row)

    if config_changed:
        config["dedup"] = dedup_config
        _save_full_config(config)

    if parent_count or dup_count:
        parts = []
        if parent_count:
            parts.append(f"{parent_count} parent/head row(s)")
        if dup_count:
            parts.append(f"{dup_count} duplicate row(s)")
        print(f"\nFiltered: removed {' and '.join(parts)} from per-stream input")

    return filtered


def _row_label(row, skip_cols):
    for i, v in enumerate(row):
        if i in skip_cols:
            continue
        sv = str(v or "").strip()
        if sv:
            return sv
    return "(unknown)"


def _parse_count_value(val):
    """Parse a count-cell value into a non-negative int, or None if invalid."""
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        num = float(s)
    except ValueError:
        return None
    if num < 0 or num != int(num):
        return None
    return int(num)


def extract_cameras(
    rows, mfr_col, model_col, count=False, filepath=None, missing=None, count_col=None
):
    """Extract unique cameras from rows.

    count=True aggregates per (manufacturer, model): +1 per row normally, or
    the summed value of rows' count_col cells when count_col is given.
    Invalid count cells abort with an error listing the offending rows.
    """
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
    bad_count_rows = []

    def _row_count(idx, row):
        """Per-row unit count: 1, or the count_col value when counting by column."""
        if count_col is None:
            return 1
        raw = row[count_col] if count_col < len(row) else None
        parsed = _parse_count_value(raw)
        if parsed is None:
            shown = str(raw).strip() if raw is not None and str(raw).strip() else "(empty)"
            bad_count_rows.append((idx + 2, shown))
            return 0
        return parsed

    for idx, row in enumerate(filtered_rows):
        if model_col is None:
            raw = str(row[mfr_col] or "").strip()
            if not raw:
                if missing is not None:
                    missing.append(
                        {
                            "file": filepath,
                            "row": idx + 2,
                            "label": _row_label(row, {mfr_col}),
                            "count": _row_count(idx, row),
                        }
                    )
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
                if missing is not None:
                    missing.append(
                        {
                            "file": filepath,
                            "row": idx + 2,
                            "label": _row_label(row, {mfr_col, model_col}),
                            "count": _row_count(idx, row),
                        }
                    )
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
            # Model column may repeat the manufacturer name ("Advidia A-54-V2").
            _, model = match_manufacturer(raw_model, config)
            model = strip_description(model, descriptions)

        if model:
            key = (manufacturer, model)
            if count:
                cameras[key] = cameras.get(key, 0) + _row_count(idx, row)
            else:
                cameras[key] = True

    if bad_count_rows:
        print(
            f"\nError: invalid count value in column {count_col + 1} "
            f"for {len(bad_count_rows)} row(s):"
        )
        for row_num, val in bad_count_rows:
            print(f"  - {filepath or '(unknown file)'}, row {row_num}: {val}")
        sys.exit(1)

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


def write_cameras_to_db(cameras, specs, db, dry_run=False):
    spec_label = ", ".join(specs)
    new_cameras = []
    existing_missing_spec = []
    existing_has_spec = []

    for mfr, model in sorted(cameras):
        matches = db.find(manufacturer=mfr, model=model)
        existing = matches[0] if matches else None
        if existing is None:
            new_cameras.append((mfr, model))
        elif any(s not in existing or existing.get(s) is None for s in specs):
            existing_missing_spec.append((mfr, model, existing))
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
        for mfr, model, _existing in existing_missing_spec:
            print(f"  {mfr} {model}")
        if not dry_run:
            for _mfr, _model, existing in existing_missing_spec:
                existing["status"] = "research"
                existing["to_research"] = specs
                db.save(existing)
        to_research.extend(existing_missing_spec)

    if new_cameras:
        print(f"\n{len(new_cameras)} cameras not in database (will be added):")
        for mfr, model in new_cameras:
            print(f"  {mfr} {model}")
        if not dry_run:
            for mfr, model in new_cameras:
                db.save(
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


def _load_full_config():
    path = Path.cwd() / "camdb.toml"
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def _save_full_config(config):
    path = Path.cwd() / "camdb.toml"
    with open(path, "w") as f:
        cm = config.get("column_mapping", {})
        f.write("[column_mapping]\n")
        if cm.get("combined", False):
            f.write("combined = true\n")
            f.write(f"column = {cm['column']}\n")
        else:
            f.write("combined = false\n")
            f.write(f"manufacturer_column = {cm['manufacturer_column']}\n")
            f.write(f"model_column = {cm['model_column']}\n")
        ip = cm.get("ip_column", "none")
        if isinstance(ip, int):
            f.write(f"ip_column = {ip}\n")
        else:
            f.write('ip_column = "none"\n')
        mac = cm.get("mac_column", "none")
        if isinstance(mac, int):
            f.write(f"mac_column = {mac}\n")
        else:
            f.write('mac_column = "none"\n')
        f.write(f'input_mode = "{cm.get("input_mode", "per-camera")}"\n')

        cnt = config.get("count_method", {})
        if cnt.get("method") in ("rows", "column"):
            f.write('\n[count_method]\n')
            f.write(f'method = "{cnt["method"]}"\n')
            if cnt["method"] == "column" and isinstance(cnt.get("count_column"), int):
                f.write(f'count_column = {cnt["count_column"]}\n')

        dedup = config.get("dedup", {})
        for model_key in sorted(dedup.keys()):
            decisions = dedup[model_key]
            remove = decisions.get("remove", [])
            keep = decisions.get("keep", [])
            if not remove and not keep:
                continue
            escaped = model_key.replace('"', '\\"')
            f.write(f'\n[dedup."{escaped}"]\n')
            if remove:
                items = ", ".join(f'"{s.replace(chr(34), chr(92)+chr(34))}"' for s in remove)
                f.write(f"remove = [{items}]\n")
            if keep:
                items = ", ".join(f'"{s.replace(chr(34), chr(92)+chr(34))}"' for s in keep)
                f.write(f"keep = [{items}]\n")


def prompt_columns(headers, data_rows):
    saved = _load_full_config().get("column_mapping")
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

    if ip_col is not None:
        ip_dupes = _check_address_duplicates(data_rows, ip_col)
        if ip_dupes:
            print(f"\nDuplicate IP addresses found ({len(ip_dupes)}):")
            for ip, count in sorted(ip_dupes.items(), key=lambda x: -x[1]):
                print(f"  {ip}: {count} occurrences")

    if mac_col is not None:
        mac_dupes = _check_duplicates(data_rows, mac_col)
        if mac_dupes:
            print(f"\nDuplicate MAC addresses found ({len(mac_dupes)}):")
            for mac, count in sorted(mac_dupes.items(), key=lambda x: -x[1]):
                print(f"  {mac}: {count} occurrences")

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


def _save_column_config(combined, mfr_col, model_col, ip_col=None, mac_col=None, input_mode="per-camera"):
    config = _load_full_config()
    cm = {}
    if combined:
        cm["combined"] = True
        cm["column"] = mfr_col + 1
    else:
        cm["combined"] = False
        cm["manufacturer_column"] = mfr_col + 1
        cm["model_column"] = model_col + 1
    cm["ip_column"] = (ip_col + 1) if ip_col is not None else "none"
    cm["mac_column"] = (mac_col + 1) if mac_col is not None else "none"
    cm["input_mode"] = input_mode
    config["column_mapping"] = cm
    _save_full_config(config)

    return mfr_col, model_col, ip_col, mac_col, input_mode


def _ask_count_column_number(headers):
    while True:
        raw = input("Select column number for count: ").strip()
        try:
            n = int(raw)
        except ValueError:
            print("Please enter a number.")
            continue
        if not 1 <= n <= len(headers):
            print(f"Column number must be between 1 and {len(headers)}.")
            continue
        return n - 1


def prompt_count_column(headers, data_rows):
    """Show sample rows and ask which column holds per-row item counts."""
    print()
    display_table(headers, data_rows)
    print()
    return _ask_count_column_number(headers)


def _save_count_method_config(method, count_col):
    config = _load_full_config()
    cm = {"method": method}
    if method == "column" and count_col is not None:
        cm["count_column"] = count_col + 1
    config["count_method"] = cm
    _save_full_config(config)


def resolve_count_method(method=None, count_column=None, headers=None, data_rows=None):
    """Resolve how item counts are determined.

    Returns ("rows", None) or ("column", 0-indexed col). `method` comes from
    the CLI ('rows'/'column'); when None the saved camdb.toml [count_method]
    is used, falling back to an interactive prompt whose answer is saved.
    `count_column` is a 1-indexed CLI override used when method == 'column';
    otherwise the user picks the column interactively.
    """
    prompted = False
    if method is None:
        saved = _load_full_config().get("count_method")
        if saved and saved.get("method") == "rows":
            print("Using saved count method: one item per data row")
            return "rows", None
        if (
            saved
            and saved.get("method") == "column"
            and isinstance(saved.get("count_column"), int)
            and 1 <= saved["count_column"] <= len(headers)
        ):
            print(
                f"Using saved count method: sum count column {saved['count_column']}"
            )
            return "column", saved["count_column"] - 1

        print()
        display_table(headers, data_rows)
        print()
        prompted = True
        while True:
            answer = (
                input(
                    "How should item counts be determined?\n"
                    "  1) one item per data row\n"
                    "  2) sum a count column\n"
                    "Select 1 or 2: "
                )
                .strip()
                .lower()
            )
            if answer in ("1", "rows"):
                _save_count_method_config("rows", None)
                return "rows", None
            if answer in ("2", "column"):
                method = "column"
                break
            print("Please select 1 or 2.")

    if method == "rows":
        return "rows", None

    if count_column is not None:
        if not 1 <= count_column <= len(headers):
            print(
                f"Error: --count-column {count_column} is out of range "
                f"(1-{len(headers)})"
            )
            sys.exit(1)
        return "column", count_column - 1

    if not prompted:
        print()
        display_table(headers, data_rows)
        print()
    col = _ask_count_column_number(headers)
    _save_count_method_config("column", col)
    return "column", col


def prompt_separate_columns(headers, data_rows):
    print()
    display_table(headers, data_rows)
    print()

    mfr_col = int(input("Select column number for manufacturer: ").strip()) - 1
    model_col = int(input("Select column number for model: ").strip()) - 1

    return mfr_col, model_col
