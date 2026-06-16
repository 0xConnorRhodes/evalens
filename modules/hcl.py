"""Sync Verkada Hardware Compatibility List (HCL) into camdb.third_party.

Downloads the CSV generated client-side by the Verkada HCL page, then matches
each third_party camera against the HCL by manufacturer + model and updates the
``verkada_hcl`` subdocument when the stored value differs from the latest data.
"""

import csv
import sys
import tempfile
from pathlib import Path

from pymongo import MongoClient

from modules.camera_processing import (
    MONGO_COLL,
    MONGO_DB,
    MONGO_URI,
    load_manufacturer_config,
    match_manufacturer,
)

HCL_URL = "https://www.verkada.com/security-cameras/command-connector/hcl/?page=1"


def download_hcl_csv():
    """Drive the Verkada HCL page with Playwright and return the CSV text.

    The page generates the CSV client-side via JavaScript when the "CSV" button
    is clicked, so a headless browser is required to trigger the download.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        try:
            page.goto(HCL_URL, wait_until="networkidle", timeout=30000)
            page.wait_for_selector("table", timeout=15000)
            # The CSV <button> is hidden on small viewports; make sure it's
            # visible before clicking so the click actually reaches the <a>.
            page.wait_for_selector("button:has-text('CSV')", state="visible", timeout=10000)
            with page.expect_download(timeout=30000) as dl_info:
                page.get_by_role("button", name="CSV").click()
            download = dl_info.value
            with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tf:
                tmp_path = tf.name
            download.save_as(tmp_path)
            return Path(tmp_path).read_text()
        finally:
            browser.close()


def parse_hcl_csv(text):
    """Parse the HCL CSV into a list of row dicts.

    The file has a few banner lines before the actual ``Manufacturer,...``
    header; we skip everything up to that header.
    """
    lines = text.splitlines()
    header_idx = next(
        i for i, line in enumerate(lines) if line.startswith("Manufacturer,")
    )
    reader = csv.DictReader(lines[header_idx:])
    rows = []
    for row in reader:
        model = (row.get("Model Name") or "").strip()
        if not model:
            continue
        rows.append(
            {
                "manufacturer": (row.get("Manufacturer") or "").strip(),
                "model": model,
                "minimum_firmware_version": (
                    row.get("Minimum Firmware Supported") or ""
                ).strip()
                or None,
                "notes": (row.get("Notes") or "").strip() or None,
            }
        )
    return rows


def _norm_model(model):
    return (model or "").strip().lower()


def _bare_model(model, mfr_key, mfr_config):
    """Strip a recognized manufacturer prefix from a model string.

    Falls back to the original model if no prefix matches (many third_party
    models already omit the manufacturer name).
    """
    matched_key, remaining = match_manufacturer(model, mfr_config)
    if matched_key == mfr_key and remaining:
        return remaining.strip()
    return model.strip()


def build_hcl_lookup(hcl_rows, mfr_config):
    """Index HCL rows by ``(db_manufacturer_key, normalized_model)``.

    Each HCL manufacturer name is mapped to a DB manufacturer key via the
    existing manufacturer_names config. Rows whose manufacturer has no DB key
    are skipped (we have nothing to match them against).

    Returns ``(lookup, skipped_mfrs)`` where ``lookup`` maps
    ``(mfr_key, normalized_model) -> {minimum_firmware_version, notes}``.
    """
    lookup = {}
    skipped_mfrs = set()
    for row in hcl_rows:
        db_key, _ = match_manufacturer(row["manufacturer"], mfr_config)
        if db_key is None:
            skipped_mfrs.add(row["manufacturer"])
            continue
        key = (db_key, _norm_model(row["model"]))
        # If a model appears multiple times for the same manufacturer, keep
        # the first occurrence (deterministic given CSV ordering).
        lookup.setdefault(
            key,
            {
                "minimum_firmware_version": row["minimum_firmware_version"],
                "notes": row["notes"],
            },
        )
    return lookup, skipped_mfrs


def build_hcl_models_by_mfr(hcl_rows, mfr_config):
    """Map ``mfr_key -> {normalized_model: original_model}`` for fuzzy hints."""
    by_mfr = {}
    for row in hcl_rows:
        db_key, _ = match_manufacturer(row["manufacturer"], mfr_config)
        if db_key is None:
            continue
        by_mfr.setdefault(db_key, {})[_norm_model(row["model"])] = row["model"]
    return by_mfr


def _find_similar_hcl_models(model, mfr_key, models_by_mfr, limit=3):
    """Return HCL models for the same manufacturer that look like ``model``.

    Used to surface likely matches when an exact lookup fails (e.g. the DB
    stores ``20175DN`` while the HCL has ``AV20175DN``).
    """
    candidates = models_by_mfr.get(mfr_key, {})
    if not candidates:
        return []
    needle = _norm_model(model)
    if not needle:
        return []
    hits = []
    for norm, original in candidates.items():
        if needle in norm or norm in needle:
            hits.append(original)
        if len(hits) >= limit:
            break
    return hits


def _candidate_models(doc, mfr_key, mfr_config):
    """Return all model strings to try when looking up a doc in the HCL.

    The primary model (with any manufacturer prefix stripped) comes first,
    followed by each alias from the doc's ``also_matches`` array. Each alias
    may itself contain ``/``-separated variants (e.g. ``P3346/P3346V``).
    """
    candidates = []
    model = doc.get("model")
    if model:
        candidates.append(_bare_model(model, mfr_key, mfr_config))
    for alias in doc.get("also_matches") or []:
        for piece in alias.split("/"):
            piece = piece.strip()
            if piece:
                candidates.append(piece)
    return candidates


def _compute_new_hcl(doc, lookup, mfr_config):
    """Return the desired ``verkada_hcl`` dict for a doc, or None if unknown.

    Returns ``None`` when the doc has no manufacturer/model, so the caller can
    skip it entirely.
    """
    mfr_key = doc.get("manufacturer")
    if not mfr_key:
        return None
    if not doc.get("model"):
        return None
    for candidate in _candidate_models(doc, mfr_key, mfr_config):
        entry = lookup.get((mfr_key, _norm_model(candidate)))
        if entry is not None:
            new = {"listed": True}
            if entry["minimum_firmware_version"] is not None:
                new["minimum_firmware_version"] = entry["minimum_firmware_version"]
            if entry["notes"] is not None:
                new["notes"] = entry["notes"]
            return new
    return {"listed": False}


def _hcl_diff(old, new):
    """Human-readable description of what would change."""
    parts = []
    if old.get("listed") != new.get("listed"):
        parts.append(f"listed: {old.get('listed')} -> {new.get('listed')}")
    for field in ("minimum_firmware_version", "notes"):
        ov = old.get(field)
        nv = new.get(field)
        if ov != nv:
            parts.append(f"{field}: {ov!r} -> {nv!r}")
    return "; ".join(parts)


def _print_camera_details(doc):
    """Print every field of a camera doc (except ``_id``) for review."""
    for key in sorted(doc.keys()):
        if key == "_id":
            continue
        print(f"    {key}: {doc[key]}")


def _prompt_delist(doc, old, models_by_mfr, dry_run):
    """Prompt the user to delist, delete, leave unchanged, or quit.

    Returns one of ``"delist"``, ``"delete"``, ``"skip"``, or ``"quit"``.
    """
    label = f"{doc.get('manufacturer')}/{doc.get('model')}"
    print(f"\n  {label}")
    print(f"    (not found in latest HCL — was listed=True)")
    _print_camera_details(doc)
    similar = _find_similar_hcl_models(
        doc.get("model", ""), doc.get("manufacturer", ""), models_by_mfr
    )
    if similar:
        print(f"    [hint] similar in HCL: {', '.join(similar)}")
    if dry_run:
        return "skip"
    print()
    while True:
        resp = input(
            "  1) Delist (set listed=False)\n"
            "  2) Delete (remove from database)\n"
            "  3) Leave unchanged\n"
            "  4) Quit\n"
            "  Choose [3]: "
        ).strip()
        if resp in ("", "3"):
            return "skip"
        if resp == "1":
            return "delist"
        if resp == "2":
            return "delete"
        if resp == "4":
            return "quit"
        print("  Enter 1, 2, 3, or 4.")


def cmd_hcl_sync(args, coll=None):
    """Download the latest HCL and update camdb.third_party.verkada_hcl."""
    owns_client = coll is None
    if owns_client:
        client = MongoClient(MONGO_URI)
        coll = client[MONGO_DB][MONGO_COLL]

    try:
        print("Downloading HCL CSV from Verkada...", file=sys.stderr)
        csv_text = download_hcl_csv()
        hcl_rows = parse_hcl_csv(csv_text)
        print(f"Parsed {len(hcl_rows)} HCL entries.", file=sys.stderr)

        mfr_config = load_manufacturer_config()
        lookup, skipped_mfrs = build_hcl_lookup(hcl_rows, mfr_config)
        models_by_mfr = build_hcl_models_by_mfr(hcl_rows, mfr_config)
        print(
            f"Indexed {len(lookup)} unique (manufacturer, model) entries; "
            f"{len(skipped_mfrs)} HCL manufacturers have no DB counterpart.",
            file=sys.stderr,
        )
        if skipped_mfrs:
            print(
                f"  Skipped HCL manufacturers: {', '.join(sorted(skipped_mfrs))}",
                file=sys.stderr,
            )

        query = {}
        mfr_filter = getattr(args, "manufacturer", None)
        if mfr_filter:
            keys = [k.strip() for k in mfr_filter.split(",") if k.strip()]
            query["manufacturer"] = {"$in": keys}

        dry_run = getattr(args, "dry_run", False)

        # First pass: classify every doc.
        will_write = []  # (doc, new_hcl, diff) - on HCL, write directly
        delist_candidates = []  # (doc, old_hcl) - currently True, not in HCL
        unchanged = 0

        for doc in coll.find(query):
            new = _compute_new_hcl(doc, lookup, mfr_config)
            if new is None:
                continue
            old = doc.get("verkada_hcl") or {}
            was_listed = bool(old.get("listed"))

            if new.get("listed") is True:
                if old != new:
                    will_write.append((doc, new, _hcl_diff(old, new)))
                else:
                    unchanged += 1
            elif was_listed:
                # Currently True but not in HCL - prompt before delisting.
                delist_candidates.append((doc, old))
            else:
                # Was False/missing, still not on HCL - no semantic change.
                unchanged += 1

        # Write on-HCL updates directly (firmware always trusts HCL).
        print(file=sys.stderr)
        print(f"Applying {len(will_write)} on-HCL updates...", file=sys.stderr)
        for doc, new, diff in will_write:
            label = f"{doc.get('manufacturer')}/{doc.get('model')}"
            print(f"  - {label}  ({diff})", file=sys.stderr)
            if not dry_run:
                coll.update_one({"_id": doc["_id"]}, {"$set": {"verkada_hcl": new}})

        # Prompt for delist candidates one at a time.
        delisted = 0
        deleted = 0
        kept = 0
        if delist_candidates:
            print(file=sys.stderr)
            print(
                f"{len(delist_candidates)} camera(s) are currently listed=True "
                f"but absent from the latest HCL.",
                file=sys.stderr,
            )
            try:
                for doc, old in delist_candidates:
                    action = _prompt_delist(doc, old, models_by_mfr, dry_run)
                    if action == "delist":
                        if not dry_run:
                            coll.update_one(
                                {"_id": doc["_id"]},
                                {"$set": {"verkada_hcl": {"listed": False}}},
                            )
                        delisted += 1
                    elif action == "delete":
                        if not dry_run:
                            coll.delete_one({"_id": doc["_id"]})
                        deleted += 1
                    elif action == "quit":
                        kept += len(delist_candidates) - delisted - deleted - kept
                        break
                    else:
                        kept += 1
            except KeyboardInterrupt:
                print("\nPrompting interrupted.", file=sys.stderr)

        print(file=sys.stderr)
        print("=" * 70, file=sys.stderr)
        mode = "[DRY RUN] " if dry_run else ""
        print(f"{mode}On-HCL updates applied: {len(will_write)}", file=sys.stderr)
        print(f"{mode}Delisted:              {delisted}", file=sys.stderr)
        print(f"{mode}Deleted:               {deleted}", file=sys.stderr)
        print(f"{mode}Kept listed:           {kept}", file=sys.stderr)
        print(f"{mode}Unchanged:             {unchanged}", file=sys.stderr)
    finally:
        if owns_client:
            client.close()
