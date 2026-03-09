import sys

import xlsxwriter
from collections import defaultdict
from pathlib import Path

from .manufacturer_map import load_mappings, map_to_yaml_name
from .yaml_db import load_entries, load_as_lookup


def deduplicate_by_ip(
    rows: list[dict],
    model_col: str,
    manufacturer_col: str,
    ip_col: str,
    accept_duplicate_ips: bool = False,
) -> dict[tuple[str, str], int]:
    """
    Group rows by IP and deduplicate, detecting conflicts.
    Returns {(model, manufacturer): count}.
    """
    ip_groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        ip = row.get(ip_col, "").strip()
        if ip:
            ip_groups[ip].append(row)

    result: dict[tuple[str, str], int] = {}
    for ip, group in ip_groups.items():
        models = {row.get(model_col, "").strip() for row in group} - {""}
        manufacturers = {row.get(manufacturer_col, "").strip() for row in group} - {""}

        if len(models) > 1 or len(manufacturers) > 1:
            if accept_duplicate_ips:
                print(f"Info: Duplicate IP {ip} with different models/manufacturers - counting all")
                for row in group:
                    model = row.get(model_col, "").strip()
                    manufacturer = row.get(manufacturer_col, "").strip()
                    if model and manufacturer:
                        key = (model, manufacturer)
                        result[key] = result.get(key, 0) + 1
            else:
                print(f"Error: Conflicting data for IP {ip}")
                print(f"  Models: {models}")
                print(f"  Manufacturers: {manufacturers}")
                print("Manual investigation required.")
                sys.exit(1)
        else:
            if models and manufacturers:
                key = (next(iter(models)), next(iter(manufacturers)))
                result[key] = result.get(key, 0) + len(group)

    return result


def _parse_resolution(res: str) -> float | None:
    """Parse resolution string to megapixels."""
    if not res:
        return None
    res = res.strip().upper()
    if res.endswith("MP"):
        try:
            return float(res[:-2])
        except ValueError:
            return None
    if res == "4K":
        return 8.0
    return None


def get_verkada_equivalent(specs: dict, verkada_entries: list[dict]) -> str:
    """Find the first Verkada camera matching the given specs by resolution."""
    res_mp = _parse_resolution(specs.get("resolution", ""))
    if res_mp is None:
        return ""

    for v in verkada_entries:
        v_mp = _parse_resolution(v.get("resolution", ""))
        if v_mp is not None and abs(v_mp - res_mp) < 0.1:
            return v.get("model", "")

    return ""


def _get_lens_type(is_varifocal) -> str:
    if is_varifocal is True:
        return "varifocal"
    elif is_varifocal is False:
        return "fixed"
    return ""


def _supports_onvif_profile_s(onvif_profile) -> bool:
    if isinstance(onvif_profile, list):
        return "S" in onvif_profile
    return onvif_profile == "S"


def generate_research_sheet(
    model_counts: dict[tuple[str, str], int],
    data_dir: Path,
    output_path: Path,
) -> Path:
    """
    Generate a research sheet XLSX for the cameras in model_counts.
    Output columns: Manufacturer, Model, Count, Lens Type, Environment,
                    Form Factor, Resolution, Verkada Equivalent.
    Returns path to the written file.
    """
    verkada_entries = load_entries(data_dir / "verkada.yml")

    mappings = load_mappings(data_dir)
    manufacturers = {mfg for (_, mfg) in model_counts}

    manufacturer_dbs: dict[str, dict[str, dict]] = {}
    display_names: dict[str, str] = {}
    for mfg in manufacturers:
        yaml_name = map_to_yaml_name(mfg, mappings) or mfg.lower()
        display_names[mfg] = yaml_name.title()
        yaml_file = data_dir / f"{yaml_name}.yml"
        db = load_as_lookup(yaml_file)
        manufacturer_dbs[mfg] = db
        if not db:
            print(f"Warning: No data found in {yaml_file} for {mfg}.")
        else:
            print(f"Loaded {len(db)} models for {mfg}")

    output_rows = []
    for (model, manufacturer), count in sorted(model_counts.items(), key=lambda x: x[1], reverse=True):
        db = manufacturer_dbs.get(manufacturer, {})
        specs = db.get(model, {})
        output_rows.append({
            "Manufacturer": display_names.get(manufacturer, manufacturer),
            "Model": model,
            "Count": count,
            "Lens Type": _get_lens_type(specs.get("varifocal")),
            "Environment": specs.get("environment", ""),
            "Form Factor": specs.get("form_factor", ""),
            "Resolution": specs.get("resolution", ""),
            "Verkada Equivalent": get_verkada_equivalent(specs, verkada_entries),
            "On Verkada HCL": bool(specs.get("verkada_hcl", {}).get("listed")),
            "ONVIF-S": _supports_onvif_profile_s(specs.get("onvif_profile")),
            "Known Compatible": bool(specs.get("verkada_hcl", {}).get("listed")) or _supports_onvif_profile_s(specs.get("onvif_profile")),
        })

    total = len(output_rows)
    has_specs = sum(1 for r in output_rows if r["Resolution"] or r["Form Factor"] or r["Environment"])
    on_hcl = sum(1 for r in output_rows if r["On Verkada HCL"])
    no_info = sum(1 for r in output_rows if not r["On Verkada HCL"] and not (r["Resolution"] or r["Form Factor"] or r["Environment"]))

    print(f"\nCamera summary ({total} unique models):")
    print(f"  Have spec info in camdb:  {has_specs}/{total}")
    print(f"  On Verkada HCL:           {on_hcl}/{total}")
    print(f"  Not on HCL, no spec info: {no_info}/{total}")

    fieldnames = ["Manufacturer", "Model", "Count", "Lens Type", "Environment", "Form Factor", "Resolution", "Verkada Equivalent", "On Verkada HCL", "ONVIF-S", "Known Compatible"]
    hcl_col = fieldnames.index("On Verkada HCL")
    onvif_s_col = fieldnames.index("ONVIF-S")
    known_compatible_col = fieldnames.index("Known Compatible")
    wb = xlsxwriter.Workbook(str(output_path))
    ws = wb.add_worksheet()
    checkbox_fmt = wb.add_format({"checkbox": True})

    for col, name in enumerate(fieldnames):
        ws.write(0, col, name)

    for row_idx, row in enumerate(output_rows, start=1):
        for col_idx, field in enumerate(fieldnames):
            value = row[field]
            if col_idx in (hcl_col, onvif_s_col, known_compatible_col):
                ws.write_boolean(row_idx, col_idx, value, checkbox_fmt)
            else:
                ws.write(row_idx, col_idx, value)

    wb.close()

    print(f"Wrote {len(output_rows)} rows to {output_path}")
    return output_path
