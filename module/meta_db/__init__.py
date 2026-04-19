"""meta_db - Modular camera database utilities for CSV/HCL analysis and DB import."""

from .hcl_downloader import download_hcl
from .hcl_parser import (
    normalize_manufacturer,
    normalize_model,
    load_hcl_csv,
    find_model_in_hcl,
)
from .mongo_db import load_model_set, load_entries, save_entries, load_as_lookup
from .manufacturer_map import load_mappings, map_to_yaml_name
from .model_merger import find_missing_models, add_missing_models
from .hcl_updater import build_hcl_entry, update_all_from_hcl
from .research_sheet import (
    deduplicate_by_ip,
    get_verkada_equivalent,
    generate_research_sheet,
)

__all__ = [
    "download_hcl",
    "normalize_manufacturer",
    "normalize_model",
    "load_hcl_csv",
    "find_model_in_hcl",
    "load_model_set",
    "load_entries",
    "save_entries",
    "load_as_lookup",
    "load_mappings",
    "map_to_yaml_name",
    "find_missing_models",
    "add_missing_models",
    "build_hcl_entry",
    "update_all_from_hcl",
    "deduplicate_by_ip",
    "get_verkada_equivalent",
    "generate_research_sheet",
]
